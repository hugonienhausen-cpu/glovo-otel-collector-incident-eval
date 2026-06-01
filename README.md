# glovo-otel-collector-incident — Skill Eval

Evaluation harness for the `glovo-otel-collector-incident` OpenCode skill.

Tests whether the skill produces correct YAML fixes, proper metric name formatting (underscores → dots), and well-drafted team pages for the Glovo High Volume Active Series alert.

## Repo structure

```
.
├── skill/
│   ├── SKILL.md          ← paste the skill documentation here
│   └── evals/
│       └── evals.json    ← 3 eval test cases with assertions
├── eval_runner.py        ← runs evals via `opencode run`
└── workspace/            ← created on first run; eval outputs land here
```

## Prerequisites

- [OpenCode](https://opencode.ai) installed and configured with a provider  
  (`opencode` must be on your PATH and able to run `opencode run "hello"`)
- Python 3.8+

Verify both work:

```bash
opencode run "say hello"
python3 --version
```

## Setup

1. Clone the repo:

   ```bash
   git clone <repo-url>
   cd glovo-otel-collector-incident-eval
   ```

2. Paste the skill documentation into `skill/SKILL.md`.  
   The file is intentionally blank — the skill owner provides the content.

## Running evals

```bash
python3 eval_runner.py
```

Each run creates a new iteration folder under `workspace/`:

```
workspace/
└── iteration-1/
    ├── eval-1/
    │   ├── with_skill/
    │   │   ├── outputs/response.txt   ← actual LLM output
    │   │   ├── timing.json
    │   │   └── grading.json           ← per-assertion pass/fail + evidence
    │   └── without_skill/
    │       └── ...
    ├── eval-2/ ...
    ├── eval-3/ ...
    └── benchmark.json                 ← overall pass rates
```

The runner compares two conditions for every eval:

| Condition | What the LLM receives |
|---|---|
| `without_skill` | The raw eval prompt only |
| `with_skill` | The skill documentation prepended to the prompt |

A higher pass rate in `with_skill` vs `without_skill` means the skill is adding value.

## How grading works

After each LLM run, `eval_runner.py` calls `opencode run` again for each assertion, acting as an LLM-as-judge. It feeds the response + assertion and asks for a structured `{"passed": true/false, "evidence": "..."}` verdict.

## Customising evals

Edit `skill/evals/evals.json` to add, remove, or change test cases. Each case has:

- `prompt` — what gets sent to the LLM
- `expected_output` — human-readable description of what a good answer looks like
- `assertions` — specific, checkable claims the judge evaluates one by one
