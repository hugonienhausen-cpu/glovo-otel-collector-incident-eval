import concurrent.futures
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

# --- Configuration ---
CONFIG_FILE = "eval_config.jsonc"
WORKSPACE_DIR = "workspace"

_DEFAULTS = {
    "run_model": None,
    "judge_model": None,
    "skill_file": "skill/SKILL.md",
    "evals_file": "skill/evals/evals.json",
    "timeout_seconds": 300,
    "workers": None,  # None = one worker per eval
}

# Lock used to flush each eval's buffered output atomically.
_print_lock = threading.Lock()


def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r") as f:
            raw = f.read()
        # Strip // line comments and /* block comments */ so standard json.loads works.
        raw = re.sub(r"//[^\n]*", "", raw)
        raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
        user_cfg = json.loads(raw)
    else:
        user_cfg = {}
    cfg = {**_DEFAULTS, **{k: v for k, v in user_cfg.items() if v is not None or k not in _DEFAULTS}}
    # Ensure null values fall back to defaults
    for key, default in _DEFAULTS.items():
        if cfg.get(key) is None and default is not None:
            cfg[key] = default
    return cfg


def load_evals(evals_file):
    if not os.path.exists(evals_file):
        raise FileNotFoundError(f"Could not find {evals_file}. Please create it first.")
    with open(evals_file, "r") as f:
        return json.load(f)


def load_skill(skill_file):
    if not os.path.exists(skill_file):
        return None
    with open(skill_file, "r") as f:
        content = f.read().strip()
    return content if content else None


def get_next_iteration_dir():
    Path(WORKSPACE_DIR).mkdir(parents=True, exist_ok=True)
    existing_iters = [d for d in os.listdir(WORKSPACE_DIR) if d.startswith("iteration-")]
    next_num = len(existing_iters) + 1
    iter_dir = os.path.join(WORKSPACE_DIR, f"iteration-{next_num}")
    os.makedirs(iter_dir, exist_ok=True)
    return iter_dir


def setup_eval_dirs(iter_dir, eval_name):
    base_path = os.path.join(iter_dir, eval_name)
    dirs = {
        "with_skill": os.path.join(base_path, "with_skill"),
        "without_skill": os.path.join(base_path, "without_skill"),
    }
    for path in dirs.values():
        os.makedirs(os.path.join(path, "outputs"), exist_ok=True)
    return dirs


def run_opencode(prompt, model=None, timeout=300, label="", log=print):
    """
    Invoke `opencode run` with the given prompt and return (output_text, duration_ms).
    Raises RuntimeError if the command fails.
    """
    if label:
        log(f"      [opencode run] {label}")

    cmd = ["opencode", "run"]
    if model:
        cmd += ["--model", model]
    cmd.append(prompt)

    start = time.time()
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    duration_ms = int((time.time() - start) * 1000)

    if result.returncode != 0:
        raise RuntimeError(
            f"opencode run failed (exit {result.returncode}):\n{result.stderr}"
        )

    return result.stdout.strip(), duration_ms


def execute_llm_run(prompt, condition, output_dir, skill_content, model=None, timeout=300, log=print):
    """
    Run the eval prompt through opencode, with or without the skill injected.
    Returns a timing dict and writes the raw output to outputs/response.txt.
    """
    log(f"    -> Running {condition} agent...")

    if condition == "with_skill" and skill_content:
        full_prompt = (
            "You are an expert incident responder. "
            "Use the following skill documentation to guide your response.\n\n"
            f"--- SKILL START ---\n{skill_content}\n--- SKILL END ---\n\n"
            f"Now answer the following:\n\n{prompt}"
        )
    else:
        full_prompt = prompt

    output_text, duration_ms = run_opencode(full_prompt, model=model, timeout=timeout, label=condition, log=log)

    output_path = os.path.join(output_dir, "outputs", "response.txt")
    with open(output_path, "w") as f:
        f.write(output_text)

    return {"duration_ms": duration_ms}


def grade_outputs(assertions, output_dir, model=None, timeout=300, log=print):
    """
    Use opencode as an LLM judge to evaluate each assertion against the saved response.
    """
    log(f"    -> Grading with LLM judge...")

    response_path = os.path.join(output_dir, "outputs", "response.txt")
    if not os.path.exists(response_path):
        raise FileNotFoundError(f"No response to grade at {response_path}")

    with open(response_path, "r") as f:
        response_text = f.read()

    results = []
    passed_count = 0

    for i, assertion in enumerate(assertions, 1):
        judge_prompt = (
            "You are a strict evaluator. "
            "Given the following AI response and a single assertion, "
            "decide if the assertion PASSES or FAILS.\n\n"
            f"--- RESPONSE ---\n{response_text}\n--- END RESPONSE ---\n\n"
            f"Assertion: {assertion}\n\n"
            "Reply in this exact JSON format and nothing else:\n"
            '{"passed": true, "evidence": "<one sentence explaining why>"}\n'
            "or\n"
            '{"passed": false, "evidence": "<one sentence explaining why>"}'
        )

        log(f"       Assertion {i}/{len(assertions)}: {assertion[:60]}...")
        try:
            judge_output, _ = run_opencode(judge_prompt, model=model, timeout=timeout, label=f"judge assertion {i}", log=log)

            # Extract the JSON block from the judge output (it may include extra text)
            json_start = judge_output.find("{")
            json_end = judge_output.rfind("}") + 1
            if json_start == -1 or json_end == 0:
                raise ValueError("No JSON object found in judge output")

            verdict = json.loads(judge_output[json_start:json_end])
            passed = bool(verdict.get("passed", False))
            evidence = verdict.get("evidence", judge_output)

        except Exception as e:
            passed = False
            evidence = f"Grading error: {e}"

        if passed:
            passed_count += 1

        status = "PASS" if passed else "FAIL"
        log(f"         -> {status}")

        results.append({
            "text": assertion,
            "passed": passed,
            "evidence": evidence,
        })

    return {
        "assertion_results": results,
        "summary": {
            "passed": passed_count,
            "failed": len(assertions) - passed_count,
            "total": len(assertions),
            "pass_rate": passed_count / len(assertions) if assertions else 1.0,
        },
    }


def process_eval(test_case, iter_dir, skill_content, run_model, judge_model, timeout):
    """
    Run a single test case end-to-end (both conditions + grading).

    All output is buffered and flushed atomically to stdout when the eval
    completes, so parallel workers don't interleave their log lines.

    Returns a dict of {"{eval_name}/{condition}": grading} ready to merge
    into all_grading.
    """
    lines = []
    log = lines.append

    eval_id = test_case.get("id", "unknown")
    eval_name = f"eval-{eval_id}"

    log(f"\n{'─'*60}")
    log(f"Test case: {eval_name}")
    log(f"Prompt: {test_case['prompt'][:80]}...")
    log(f"{'─'*60}")

    dirs = setup_eval_dirs(iter_dir, eval_name)
    grading_results = {}

    for condition in ["without_skill", "with_skill"]:
        target_dir = dirs[condition]

        timing = execute_llm_run(
            prompt=test_case["prompt"],
            condition=condition,
            output_dir=target_dir,
            skill_content=skill_content,
            model=run_model,
            timeout=timeout,
            log=log,
        )
        with open(os.path.join(target_dir, "timing.json"), "w") as f:
            json.dump(timing, f, indent=2)

        grading = grade_outputs(
            assertions=test_case.get("assertions", []),
            output_dir=target_dir,
            model=judge_model,
            timeout=timeout,
            log=log,
        )
        with open(os.path.join(target_dir, "grading.json"), "w") as f:
            json.dump(grading, f, indent=2)

        grading_results[f"{eval_name}/{condition}"] = grading

    # Flush this eval's output as one atomic block.
    with _print_lock:
        print("\n".join(lines))

    return grading_results


def print_benchmark_summary(iter_dir, all_grading):
    """Print a side-by-side with_skill vs without_skill comparison and write benchmark.json."""

    # Collect all eval names in a stable order.
    eval_names = sorted({k.rsplit("/", 1)[0] for k in all_grading})

    rows = []
    for eval_name in eval_names:
        without = all_grading.get(f"{eval_name}/without_skill", {}).get("summary", {})
        with_ = all_grading.get(f"{eval_name}/with_skill", {}).get("summary", {})
        without_rate = without.get("pass_rate", 0.0)
        with_rate = with_.get("pass_rate", 0.0)
        rows.append({
            "name": eval_name,
            "without": without,
            "with": with_,
            "delta_pp": (with_rate - without_rate) * 100,
        })

    # Aggregate per-condition totals.
    total_without_passed = sum(r["without"].get("passed", 0) for r in rows)
    total_without_total  = sum(r["without"].get("total",  0) for r in rows)
    total_with_passed    = sum(r["with"].get("passed", 0) for r in rows)
    total_with_total     = sum(r["with"].get("total",  0) for r in rows)

    total_without_rate = total_without_passed / total_without_total if total_without_total else 0.0
    total_with_rate    = total_with_passed    / total_with_total    if total_with_total    else 0.0
    total_delta_pp     = (total_with_rate - total_without_rate) * 100

    def fmt_rate(passed, total):
        rate = passed / total * 100 if total else 0.0
        return f"{passed}/{total} ({rate:3.0f}%)"

    def fmt_delta(delta_pp):
        sign = "+" if delta_pp >= 0 else "-"
        return f"{sign}{abs(delta_pp):.0f}pp"

    label_w = max(len(r["name"]) for r in rows) if rows else 6

    print("\n" + "=" * 66)
    print("BENCHMARK SUMMARY")
    print("=" * 66)
    print(f"  {'':>{label_w}}   {'without_skill':<18}  {'with_skill':<18}  delta")
    print(f"  {'-'*label_w}   {'-'*18}  {'-'*18}  -----")

    for r in rows:
        wo = r["without"]
        wi = r["with"]
        print(
            f"  {r['name']:>{label_w}}   "
            f"{fmt_rate(wo.get('passed',0), wo.get('total',0)):<18}  "
            f"{fmt_rate(wi.get('passed',0), wi.get('total',0)):<18}  "
            f"{fmt_delta(r['delta_pp'])}"
        )

    print(f"  {'-'*label_w}   {'─'*18}  {'─'*18}  -----")
    print(
        f"  {'TOTAL':>{label_w}}   "
        f"{fmt_rate(total_without_passed, total_without_total):<18}  "
        f"{fmt_rate(total_with_passed, total_with_total):<18}  "
        f"{fmt_delta(total_delta_pp)}"
    )
    print("=" * 66)

    benchmark = {
        "status": "completed",
        "without_skill": {
            "total_passed": total_without_passed,
            "total_assertions": total_without_total,
            "pass_rate": total_without_rate,
        },
        "with_skill": {
            "total_passed": total_with_passed,
            "total_assertions": total_with_total,
            "pass_rate": total_with_rate,
        },
        "delta_pp": total_delta_pp,
        "per_eval": {
            r["name"]: {
                "without_skill": r["without"],
                "with_skill": r["with"],
                "delta_pp": r["delta_pp"],
            }
            for r in rows
        },
    }
    with open(os.path.join(iter_dir, "benchmark.json"), "w") as f:
        json.dump(benchmark, f, indent=2)


def main():
    print("=" * 60)
    print("Eval Runner — powered by opencode run")
    print("=" * 60)

    # Verify opencode is on PATH
    if not subprocess.run(["which", "opencode"], capture_output=True).returncode == 0:
        print("ERROR: `opencode` not found on PATH. Install it first.")
        sys.exit(1)

    cfg = load_config()
    run_model = cfg["run_model"]
    judge_model = cfg["judge_model"]
    skill_file = cfg["skill_file"]
    evals_file = cfg["evals_file"]
    timeout = int(cfg["timeout_seconds"])
    workers = cfg["workers"]  # None resolved after evals are loaded

    print(f"Config loaded from {CONFIG_FILE if os.path.exists(CONFIG_FILE) else '(defaults)'}")
    print(f"  run_model   : {run_model or '(opencode default)'}")
    print(f"  judge_model : {judge_model or '(opencode default)'}")
    print(f"  skill_file  : {skill_file}")
    print(f"  evals_file  : {evals_file}")
    print(f"  timeout     : {timeout}s")

    eval_data = load_evals(evals_file)
    evals = eval_data.get("evals", [])

    # Resolve workers now that we know how many evals there are.
    if workers is None:
        workers = len(evals)
    print(f"  workers     : {workers} (parallel eval{'s' if workers != 1 else ''})")

    skill_content = load_skill(skill_file)
    if skill_content:
        print(f"\nSkill loaded from {skill_file} ({len(skill_content)} chars)")
    else:
        print(f"\nWARNING: {skill_file} is empty or missing — 'with_skill' runs will use raw prompt only")

    iter_dir = get_next_iteration_dir()
    print(f"Workspace: {iter_dir}\n")

    all_grading = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                process_eval,
                test_case, iter_dir, skill_content, run_model, judge_model, timeout,
            ): test_case
            for test_case in evals
        }
        for future in concurrent.futures.as_completed(futures):
            try:
                grading_results = future.result()
                all_grading.update(grading_results)
            except Exception as exc:
                test_case = futures[future]
                eval_id = test_case.get("id", "unknown")
                print(f"\nERROR: eval-{eval_id} failed: {exc}")

    print_benchmark_summary(iter_dir, all_grading)
    print(f"\nFull results saved to: {iter_dir}")


if __name__ == "__main__":
    main()
