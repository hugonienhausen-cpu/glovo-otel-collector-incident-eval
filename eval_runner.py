import concurrent.futures
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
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
    "context_file": None,
    "timeout_seconds": 300,
    "workers": None,    # None = one worker per eval
    "iterations": 1,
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


def get_next_run_dir():
    Path(WORKSPACE_DIR).mkdir(parents=True, exist_ok=True)
    existing_runs = [d for d in os.listdir(WORKSPACE_DIR) if d.startswith("run-")]
    next_num = len(existing_runs) + 1
    run_dir = os.path.join(WORKSPACE_DIR, f"run-{next_num}")
    os.makedirs(run_dir, exist_ok=True)
    return run_dir


def get_next_iteration_dir(run_dir):
    existing_iters = [d for d in os.listdir(run_dir) if d.startswith("iteration-")]
    next_num = len(existing_iters) + 1
    iter_dir = os.path.join(run_dir, f"iteration-{next_num}")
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

    Each call runs from a fresh, empty temp directory so the agent cannot
    browse the eval workspace (skill files, evals.json, etc.).  This is the
    only way to get a clean without_skill baseline and to prevent parallel
    workers from sharing session state through the project directory.
    """
    if label:
        log(f"      [opencode run] {label}")

    cmd = ["opencode", "run"]
    if model:
        cmd += ["--model", model]
    cmd.append(prompt)

    tmp = tempfile.mkdtemp()
    try:
        start = time.time()
        result = subprocess.run(
            cmd,
            cwd=tmp,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        duration_ms = int((time.time() - start) * 1000)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if result.returncode != 0:
        raise RuntimeError(
            f"opencode run failed (exit {result.returncode}):\n{result.stderr}"
        )

    return result.stdout.strip(), duration_ms


def execute_llm_run(prompt, condition, output_dir, skill_content, context_content=None,
                    model=None, timeout=300, log=print):
    """
    Run the eval prompt through opencode, with or without the skill injected.
    Returns a timing dict and writes the raw output to outputs/response.txt.

    Both conditions receive context_content (role + simulation rules) so the
    model can produce a complete response without blocking on missing tools.
    Only with_skill additionally receives the skill documentation.
    """
    log(f"    -> Running {condition} agent...")

    # Build the base prompt: substitute {eval_prompt} in CONTEXT.md, or
    # fall back to the raw prompt when no context is configured.
    if context_content:
        base = context_content.replace("{eval_prompt}", prompt)
    else:
        base = prompt

    if condition == "with_skill" and skill_content:
        full_prompt = (
            f"{base}\n\n"
            f"--- SKILL START ---\n{skill_content}\n--- SKILL END ---"
        )
    else:
        full_prompt = base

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


def process_eval(test_case, iter_dir, skill_content, context_content, run_model, judge_model, timeout):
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
            context_content=context_content,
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


def _stability_label(std_dev_pp: float) -> str:
    """Classify result stability based on std dev of pass rates across iterations."""
    if std_dev_pp <= 5:
        return "stable"
    elif std_dev_pp <= 15:
        return "moderate"
    return "unstable"


def _render_benchmark(all_grading, output_path, header="BENCHMARK SUMMARY", stability=None):
    """
    Render the side-by-side with_skill vs without_skill table, print it,
    and save the benchmark JSON to output_path.

    all_grading keys must be in the form "{eval_name}/{condition}".
    stability: optional dict {eval_name: {"without_skill": pp, "with_skill": pp},
                              "TOTAL":   {"without_skill": pp, "with_skill": pp}}.
               When provided, ±Xpp std-dev is embedded inline in each rate cell
               so you can see per-condition consistency across iterations.
    """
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

    total_without_passed = sum(r["without"].get("passed", 0) for r in rows)
    total_without_total  = sum(r["without"].get("total",  0) for r in rows)
    total_with_passed    = sum(r["with"].get("passed", 0) for r in rows)
    total_with_total     = sum(r["with"].get("total",  0) for r in rows)

    total_without_rate = total_without_passed / total_without_total if total_without_total else 0.0
    total_with_rate    = total_with_passed    / total_with_total    if total_with_total    else 0.0
    total_delta_pp     = (total_with_rate - total_without_rate) * 100

    has_stability = stability is not None
    col_w = 24 if has_stability else 18  # wider cells when ±Xpp is embedded
    line_w = 2 + (max(len(r["name"]) for r in rows) if rows else 6) + 3 + col_w + 2 + col_w + 2 + 7
    label_w = max(len(r["name"]) for r in rows) if rows else 6

    def fmt_rate(passed, total, stab_pp=None):
        rate = passed / total * 100 if total else 0.0
        if stab_pp is not None:
            return f"{rate:.0f}% (SD: {stab_pp:.0f}pp) ({passed}/{total})"
        return f"{passed}/{total} ({rate:3.0f}%)"

    def fmt_delta(delta_pp):
        sign = "+" if delta_pp >= 0 else "-"
        return f"{sign}{abs(delta_pp):.0f}pp"

    def get_stab(name, condition):
        if not has_stability:
            return None
        return stability.get(name, {}).get(condition)

    print("\n" + "=" * line_w)
    print(header)
    print("=" * line_w)
    print(f"  {'':>{label_w}}   {'without_skill':<{col_w}}  {'with_skill':<{col_w}}  delta")
    print(f"  {'-'*label_w}   {'-'*col_w}  {'-'*col_w}  -----")

    for r in rows:
        wo = r["without"]
        wi = r["with"]
        print(
            f"  {r['name']:>{label_w}}   "
            f"{fmt_rate(wo.get('passed', 0), wo.get('total', 0), get_stab(r['name'], 'without_skill')):<{col_w}}  "
            f"{fmt_rate(wi.get('passed', 0), wi.get('total', 0), get_stab(r['name'], 'with_skill')):<{col_w}}  "
            f"{fmt_delta(r['delta_pp'])}"
        )

    print(f"  {'-'*label_w}   {'─'*col_w}  {'─'*col_w}  -----")
    print(
        f"  {'TOTAL':>{label_w}}   "
        f"{fmt_rate(total_without_passed, total_without_total, get_stab('TOTAL', 'without_skill')):<{col_w}}  "
        f"{fmt_rate(total_with_passed, total_with_total, get_stab('TOTAL', 'with_skill')):<{col_w}}  "
        f"{fmt_delta(total_delta_pp)}"
    )
    print("=" * line_w)

    if has_stability:
        all_stds = [pp for n, d in stability.items() if n != "TOTAL" for pp in d.values()]
        overall_pp = statistics.mean(all_stds) if all_stds else 0.0
        label_str = _stability_label(overall_pp)
        descriptions = {
            "stable":   "results are consistent across iterations",
            "moderate": "some variance across iterations",
            "unstable": "high variance — treat results with caution",
        }
        print(f"  Stability: {label_str}  (avg SD: {overall_pp:.0f}pp — {descriptions[label_str]})")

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
    if has_stability:
        all_stds = [pp for n, d in stability.items() if n != "TOTAL" for pp in d.values()]
        overall_pp = statistics.mean(all_stds) if all_stds else 0.0
        benchmark["stability"] = {
            "avg_std_dev_pp": round(overall_pp, 2),
            "label": _stability_label(overall_pp),
            "per_eval": {
                n: {c: round(pp, 2) for c, pp in d.items()}
                for n, d in stability.items() if n != "TOTAL"
            },
        }
    with open(output_path, "w") as f:
        json.dump(benchmark, f, indent=2)


def print_benchmark_summary(iter_dir, all_grading):
    """Print the per-iteration summary and save benchmark.json inside iter_dir."""
    _render_benchmark(all_grading, os.path.join(iter_dir, "benchmark.json"))


def aggregate_benchmarks(run_dir, iter_dirs):
    """
    Read benchmark.json from each completed iteration, pool passed/total counts
    across all iterations, and write an aggregate_benchmark.json to run_dir.

    Pooling raw counts (not averaging rates) gives a statistically honest
    aggregate: a 5/6 and a 6/6 become 11/12, not (83% + 100%) / 2.

    Safeguard: an iteration that recorded fewer than 90% of the expected
    assertion total (e.g. due to API timeouts dropping whole evals) is
    excluded from the aggregate and reported as a warning.

    Stability (SD) is the sample standard deviation of pass rates across
    iterations per eval/condition, expressed in percentage points.
    For the TOTAL row, it is the std dev of the overall pass rate
    (all passed / all total) computed per iteration — not an average of
    per-eval standard deviations.
    """
    # ── Step 1: load all iteration benchmarks ────────────────────────────────
    loaded = []  # list of (iter_dir, benchmark_dict, assertion_total)
    for iter_dir in iter_dirs:
        path = os.path.join(iter_dir, "benchmark.json")
        if not os.path.exists(path):
            print(f"  WARNING: missing {path}, skipping from aggregate")
            continue
        with open(path) as f:
            bm = json.load(f)
        iter_assertion_total = sum(
            conditions.get(condition, {}).get("total", 0)
            for conditions in bm.get("per_eval", {}).values()
            for condition in ("without_skill", "with_skill")
        )
        loaded.append((iter_dir, bm, iter_assertion_total))

    if not loaded:
        print("  ERROR: no valid iterations found to aggregate")
        return

    # ── Step 2: safeguard — skip iterations that dropped > 10% of assertions ─
    expected_total = max(t for _, _, t in loaded)
    threshold = expected_total * 0.9

    valid = []
    for iter_dir, bm, iter_total in loaded:
        if expected_total > 0 and iter_total < threshold:
            drop_pct = (1 - iter_total / expected_total) * 100
            print(
                f"  WARNING: skipping {os.path.basename(iter_dir)} — "
                f"dropped {drop_pct:.0f}% of assertions "
                f"({iter_total}/{expected_total} recorded, threshold 90%)"
            )
        else:
            valid.append((iter_dir, bm))

    if not valid:
        print("  ERROR: all iterations were discarded — nothing to aggregate")
        return

    # ── Step 3: pool counts and collect per-iteration pass rates ─────────────
    pooled: dict[str, dict] = {}
    rates_by_key: dict[str, list] = {}          # per-eval/condition, for per-row SD
    total_rates_by_condition: dict[str, list] = {  # for TOTAL row SD
        "without_skill": [],
        "with_skill":    [],
    }

    for _iter_dir, bm in valid:
        iter_totals = {
            "without_skill": {"passed": 0, "total": 0},
            "with_skill":    {"passed": 0, "total": 0},
        }
        for eval_name, conditions in bm.get("per_eval", {}).items():
            for condition in ("without_skill", "with_skill"):
                key = f"{eval_name}/{condition}"
                cond = conditions.get(condition, {})

                # Pool counts.
                if key not in pooled:
                    pooled[key] = {"passed": 0, "total": 0}
                pooled[key]["passed"] += cond.get("passed", 0)
                pooled[key]["total"]  += cond.get("total",  0)

                # Collect per-eval/condition pass rate for per-row SD.
                rates_by_key.setdefault(key, []).append(cond.get("pass_rate", 0.0))

                # Accumulate per-iteration condition totals for TOTAL row SD.
                iter_totals[condition]["passed"] += cond.get("passed", 0)
                iter_totals[condition]["total"]  += cond.get("total",  0)

        # Record the overall pass rate for this iteration per condition.
        for condition in ("without_skill", "with_skill"):
            p = iter_totals[condition]["passed"]
            t = iter_totals[condition]["total"]
            total_rates_by_condition[condition].append(p / t if t else 0.0)

    # ── Step 4: standard deviations ──────────────────────────────────────────
    # Per-eval/condition SD.
    std_devs_pp = {
        key: (statistics.stdev(rates) * 100 if len(rates) >= 2 else 0.0)
        for key, rates in rates_by_key.items()
    }

    eval_names = sorted({k.rsplit("/", 1)[0] for k in pooled})
    stability: dict[str, dict] = {
        eval_name: {
            "without_skill": std_devs_pp.get(f"{eval_name}/without_skill", 0.0),
            "with_skill":    std_devs_pp.get(f"{eval_name}/with_skill",    0.0),
        }
        for eval_name in eval_names
    }

    # TOTAL row SD: std dev of the overall pass rate across iterations.
    # This is mathematically correct — we take the sequence of "total pass rate
    # in iteration i" and measure how much it varies, rather than averaging
    # per-eval SDs (which would not account for covariance between evals).
    stability["TOTAL"] = {
        "without_skill": (
            statistics.stdev(total_rates_by_condition["without_skill"]) * 100
            if len(total_rates_by_condition["without_skill"]) >= 2 else 0.0
        ),
        "with_skill": (
            statistics.stdev(total_rates_by_condition["with_skill"]) * 100
            if len(total_rates_by_condition["with_skill"]) >= 2 else 0.0
        ),
    }

    # ── Step 5: build all_grading and render ──────────────────────────────────
    all_grading = {}
    for key, counts in pooled.items():
        passed, total = counts["passed"], counts["total"]
        all_grading[key] = {
            "summary": {
                "passed":    passed,
                "failed":    total - passed,
                "total":     total,
                "pass_rate": passed / total if total else 0.0,
            }
        }

    n_valid   = len(valid)
    n_skipped = len(loaded) - n_valid
    header = f"AGGREGATE BENCHMARK  ({n_valid} iteration{'s' if n_valid != 1 else ''}"
    if n_skipped:
        header += f", {n_skipped} skipped"
    header += ")"

    output_path = os.path.join(run_dir, "aggregate_benchmark.json")
    _render_benchmark(all_grading, output_path, header=header, stability=stability)
    print(f"Aggregate benchmark saved to: {output_path}")


def main():
    print("=" * 60)
    print("Eval Runner — powered by opencode run")
    print("=" * 60)

    # Verify opencode is on PATH
    if not subprocess.run(["which", "opencode"], capture_output=True).returncode == 0:
        print("ERROR: `opencode` not found on PATH. Install it first.")
        sys.exit(1)

    cfg = load_config()
    run_model   = cfg["run_model"]
    judge_model = cfg["judge_model"]
    skill_file  = cfg["skill_file"]
    evals_file  = cfg["evals_file"]
    context_file = cfg.get("context_file")
    timeout     = int(cfg["timeout_seconds"])
    workers     = cfg["workers"]
    iterations  = int(cfg["iterations"])

    print(f"Config loaded from {CONFIG_FILE if os.path.exists(CONFIG_FILE) else '(defaults)'}")
    print(f"  run_model   : {run_model or '(opencode default)'}")
    print(f"  judge_model : {judge_model or '(opencode default)'}")
    print(f"  skill_file  : {skill_file}")
    print(f"  evals_file  : {evals_file}")
    print(f"  context_file: {context_file or '(none)'}")
    print(f"  timeout     : {timeout}s")
    print(f"  iterations  : {iterations}")

    eval_data = load_evals(evals_file)
    evals = eval_data.get("evals", [])

    if workers is None:
        workers = len(evals)
    print(f"  workers     : {workers} (parallel eval{'s' if workers != 1 else ''} per iteration)")

    skill_content = load_skill(skill_file)
    if skill_content:
        print(f"\nSkill loaded from {skill_file} ({len(skill_content)} chars)")
    else:
        print(f"\nWARNING: {skill_file} is empty or missing — 'with_skill' runs will use raw prompt only")

    context_content = load_skill(context_file) if context_file else None
    if context_content:
        if "{eval_prompt}" not in context_content:
            print(f"WARNING: {context_file} has no {{eval_prompt}} placeholder — prompt will be appended")
        print(f"Context loaded from {context_file} ({len(context_content)} chars)")
    elif context_file:
        print(f"WARNING: {context_file} is empty or missing — running without context injection")

    iter_dirs = []

    run_dir = get_next_run_dir()
    print(f"Run directory: {run_dir}\n")

    for i in range(iterations):
        print(f"\n{'━' * 66}")
        print(f"ITERATION {i + 1} / {iterations}")
        print(f"{'━' * 66}")

        iter_dir = get_next_iteration_dir(run_dir)
        iter_dirs.append(iter_dir)
        print(f"Workspace: {iter_dir}\n")

        all_grading = {}

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(
                    process_eval,
                    test_case, iter_dir, skill_content, context_content, run_model, judge_model, timeout,
                ): test_case
                for test_case in evals
            }
            for future in concurrent.futures.as_completed(futures):
                try:
                    all_grading.update(future.result())
                except Exception as exc:
                    test_case = futures[future]
                    eval_id = test_case.get("id", "unknown")
                    print(f"\nERROR: eval-{eval_id} failed: {exc}")

        print_benchmark_summary(iter_dir, all_grading)
        print(f"Results saved to: {iter_dir}")

    if iterations > 1:
        aggregate_benchmarks(run_dir, iter_dirs)

    print(f"\nAll results saved to: {run_dir}/")


if __name__ == "__main__":
    main()
