import json
import os
import subprocess
import sys
import time
from pathlib import Path

# --- Configuration ---
SKILL_DIR = "skill"
SKILL_FILE = os.path.join(SKILL_DIR, "SKILL.md")
WORKSPACE_DIR = "workspace"
EVALS_FILE = os.path.join(SKILL_DIR, "evals", "evals.json")

# Timeout per opencode run call (seconds). Increase if your model is slow.
OPENCODE_TIMEOUT = 300


def load_evals():
    if not os.path.exists(EVALS_FILE):
        raise FileNotFoundError(f"Could not find {EVALS_FILE}. Please create it first.")
    with open(EVALS_FILE, "r") as f:
        return json.load(f)


def load_skill():
    if not os.path.exists(SKILL_FILE):
        return None
    with open(SKILL_FILE, "r") as f:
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


def run_opencode(prompt, label=""):
    """
    Invoke `opencode run` with the given prompt and return (output_text, duration_ms).
    Raises RuntimeError if the command fails.
    """
    if label:
        print(f"      [opencode run] {label}")

    start = time.time()
    result = subprocess.run(
        ["opencode", "run", prompt],
        capture_output=True,
        text=True,
        timeout=OPENCODE_TIMEOUT,
    )
    duration_ms = int((time.time() - start) * 1000)

    if result.returncode != 0:
        raise RuntimeError(
            f"opencode run failed (exit {result.returncode}):\n{result.stderr}"
        )

    return result.stdout.strip(), duration_ms


def execute_llm_run(prompt, condition, output_dir, skill_content):
    """
    Run the eval prompt through opencode, with or without the skill injected.
    Returns a timing dict and writes the raw output to outputs/response.txt.
    """
    print(f"    -> Running {condition} agent...")

    if condition == "with_skill" and skill_content:
        full_prompt = (
            "You are an expert incident responder. "
            "Use the following skill documentation to guide your response.\n\n"
            f"--- SKILL START ---\n{skill_content}\n--- SKILL END ---\n\n"
            f"Now answer the following:\n\n{prompt}"
        )
    else:
        full_prompt = prompt

    output_text, duration_ms = run_opencode(full_prompt, label=condition)

    output_path = os.path.join(output_dir, "outputs", "response.txt")
    with open(output_path, "w") as f:
        f.write(output_text)

    return {"duration_ms": duration_ms}


def grade_outputs(assertions, output_dir):
    """
    Use opencode as an LLM judge to evaluate each assertion against the saved response.
    """
    print(f"    -> Grading with LLM judge...")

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

        print(f"       Assertion {i}/{len(assertions)}: {assertion[:60]}...")
        try:
            judge_output, _ = run_opencode(judge_prompt, label=f"judge assertion {i}")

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
        print(f"         -> {status}")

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


def print_benchmark_summary(iter_dir, all_grading):
    """Print a human-readable summary table and write benchmark.json."""
    total_passed = sum(g["summary"]["passed"] for g in all_grading.values())
    total_assertions = sum(g["summary"]["total"] for g in all_grading.values())
    overall_pass_rate = total_passed / total_assertions if total_assertions else 0.0

    print("\n" + "=" * 60)
    print("BENCHMARK SUMMARY")
    print("=" * 60)

    for eval_condition, grading in all_grading.items():
        s = grading["summary"]
        print(
            f"  {eval_condition:<30}  "
            f"{s['passed']}/{s['total']} passed  "
            f"({s['pass_rate']*100:.0f}%)"
        )

    print("-" * 60)
    print(f"  OVERALL: {total_passed}/{total_assertions} passed  ({overall_pass_rate*100:.0f}%)")
    print("=" * 60)

    benchmark = {
        "status": "completed",
        "overall_pass_rate": overall_pass_rate,
        "total_passed": total_passed,
        "total_assertions": total_assertions,
        "per_eval": {
            k: v["summary"] for k, v in all_grading.items()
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

    eval_data = load_evals()
    evals = eval_data.get("evals", [])

    skill_content = load_skill()
    if skill_content:
        print(f"Skill loaded from {SKILL_FILE} ({len(skill_content)} chars)")
    else:
        print(f"WARNING: {SKILL_FILE} is empty or missing — 'with_skill' runs will use raw prompt only")

    iter_dir = get_next_iteration_dir()
    print(f"Workspace: {iter_dir}\n")

    all_grading = {}

    for test_case in evals:
        eval_id = test_case.get("id", "unknown")
        eval_name = f"eval-{eval_id}"
        print(f"\n{'─'*60}")
        print(f"Test case: {eval_name}")
        print(f"Prompt: {test_case['prompt'][:80]}...")
        print(f"{'─'*60}")

        dirs = setup_eval_dirs(iter_dir, eval_name)

        for condition in ["without_skill", "with_skill"]:
            target_dir = dirs[condition]

            timing = execute_llm_run(
                prompt=test_case["prompt"],
                condition=condition,
                output_dir=target_dir,
                skill_content=skill_content,
            )
            with open(os.path.join(target_dir, "timing.json"), "w") as f:
                json.dump(timing, f, indent=2)

            grading = grade_outputs(
                assertions=test_case.get("assertions", []),
                output_dir=target_dir,
            )
            with open(os.path.join(target_dir, "grading.json"), "w") as f:
                json.dump(grading, f, indent=2)

            all_grading[f"{eval_name}/{condition}"] = grading

    print_benchmark_summary(iter_dir, all_grading)
    print(f"\nFull results saved to: {iter_dir}")


if __name__ == "__main__":
    main()
