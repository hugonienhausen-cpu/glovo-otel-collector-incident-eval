# Benchmark Numbers Explained

This document describes every number that appears in the benchmark output —
what it means, how it is calculated, and how to read it correctly.

---

## The two conditions

Every eval prompt is run twice:

| Condition | What the model receives |
|---|---|
| `without_skill` | The raw eval prompt only |
| `with_skill` | The skill documentation prepended to the same prompt |

A higher pass rate in `with_skill` than `without_skill` means the skill is
adding value. Equal scores mean the model already knew how to answer without
the skill.

---

## Per-iteration benchmark

Each iteration runs all eval prompts through both conditions and grades the
outputs. The result is a side-by-side table:

```
           without_skill       with_skill          delta
  ------   ------------------  ------------------  -----
  eval-1   2/6  ( 33%)         5/6  ( 83%)         +50pp
  eval-2   4/6  ( 67%)         6/6  (100%)         +33pp
  eval-3   3/4  ( 75%)         3/4  ( 75%)          +0pp
  ------   ──────────────────  ──────────────────  -----
   TOTAL   9/16 ( 56%)        14/16 ( 88%)         +31pp
```

### Pass rate — `X/Y (Z%)`

```
passed / total  (pass_rate × 100)
```

- **`passed`** — number of assertions the LLM judge marked as `true` for this
  eval under this condition.
- **`total`** — total number of assertions evaluated (`len(assertions)` from
  `evals.json`). This is fixed per eval and does not change between conditions
  or iterations.
- **`Z%`** — `passed / total × 100`, rounded to the nearest integer.

Example: `5/6 (83%)` means 5 out of 6 assertions passed, a pass rate of 83%.

### Delta — `+Xpp` / `-Xpp`

```
delta_pp = (with_skill_pass_rate − without_skill_pass_rate) × 100
```

Expressed in **percentage points (pp)**. This is a direct subtraction of two
percentages, not a relative change.

| Delta | Interpretation |
|---|---|
| `+50pp` | `with_skill` passed 50 percentage points more than `without_skill` |
| `+0pp` | The skill made no difference on this eval |
| `-10pp` | The skill made the model perform *worse* on this eval |

> **Note:** delta is not a reliability metric — it just measures the gap
> between conditions in a single iteration. A large delta on one iteration
> can still be noise if the iterations are inconsistent (see stability below).

### TOTAL row

The TOTAL row pools all assertions across all evals:

```
total_passed = sum of passed for each eval
total_total  = sum of total  for each eval
total_rate   = total_passed / total_total
total_delta  = (total_with_rate − total_without_rate) × 100
```

This is a **pooled rate**, not an average of per-eval rates. If `eval-1` has 6
assertions and `eval-3` has 4, `eval-1` has more weight in the TOTAL.

---

## Aggregate benchmark

When `iterations > 1`, a single run produces multiple iteration benchmarks and
one aggregate that combines all of them.

### Pooled counts

The aggregate does **not** average the per-iteration pass rates. Instead it
adds up the raw `passed` and `total` counts across all iterations, then
computes the pass rate from those sums.

```
aggregate_passed = sum of passed across all iterations
aggregate_total  = sum of total  across all iterations
aggregate_rate   = aggregate_passed / aggregate_total
```

**Why pooling counts is more accurate than averaging rates:**

Say `eval-1 / with_skill` scores `5/6` in iteration 1 and `6/6` in iteration 2.

- Averaging rates: `(83% + 100%) / 2 = 91.5%`
- Pooling counts: `(5+6) / (6+6) = 11/12 = 91.7%`

The difference is small here, but it becomes significant when iterations have
different numbers of assertions (e.g. if an eval was skipped in one iteration
and the total varies). Pooling counts always gives the statistically correct
result.

**Safeguard — iterations with dropped assertions:**

An iteration that recorded fewer than 90% of the expected assertion total is
automatically excluded from the aggregate and reported as a warning:

```
WARNING: skipping iteration-3 — dropped 38% of assertions (20/32 recorded, threshold 90%)
```

The expected total is the maximum assertion count observed across all
iterations (i.e. the most complete run). This safeguard prevents a partial
iteration — caused by API timeouts dropping whole eval runs — from silently
pulling the pooled counts toward a lower denominator and inflating the apparent
pass rate.

---

## Stability — `(SD: Xpp)`

The aggregate table embeds a `(SD: Xpp)` value inline with each condition's
pass rate:

```
eval-1   33% (SD: 17pp) (6/18)    83% (SD: 17pp) (15/18)    +50pp
eval-2   67%  (SD: 0pp) (12/18)   94% (SD: 10pp) (17/18)    +28pp
eval-3   50% (SD: 50pp) (6/12)    50% (SD: 50pp) (6/12)      +0pp
```

**SD** stands for **sample standard deviation**. It is not a margin of error
or confidence interval — it is a measure of how much the pass rate for that
condition varied from iteration to iteration.

### How it is calculated

For each `eval / condition` pair (e.g. `eval-1 / with_skill`), the runner
records the pass rate from each individual iteration. The `SD: Xpp` is the
**sample standard deviation** of those per-iteration pass rates, converted to
percentage points.

```
rates = [pass_rate_iter_1, pass_rate_iter_2, ..., pass_rate_iter_N]

std_dev = sqrt( Σ(rᵢ − mean(rates))² / (N − 1) )   # sample std dev (N−1)

SD: Xpp  where  X = std_dev × 100
```

Python equivalent (what the code does):

```python
import statistics
std_dev_pp = statistics.stdev(rates) * 100
```

`statistics.stdev` uses N−1 (Bessel's correction), which gives an unbiased
estimate of the population standard deviation when the number of iterations is
small (typically 3–5).

### What it means

`(SD: Xpp)` is how much the pass rate for that condition **typically varied**
from iteration to iteration.

| Value | Meaning |
|---|---|
| `(SD: 0pp)` | Identical result every iteration — fully deterministic |
| `(SD: 10pp)` | Pass rate moved by ~10 percentage points between iterations |
| `(SD: 50pp)` | Pass rate swung wildly (e.g. 0%, 100%, 50%) — result is noise |

### Stability labels

| Label | Threshold | Meaning |
|---|---|---|
| `stable` | avg SD ≤ 5pp | Results are consistent. The aggregate pass rate is trustworthy. |
| `moderate` | avg SD 6–15pp | Some variance. The trend is real but individual numbers should be treated with mild caution. |
| `unstable` | avg SD > 15pp | High variance. The aggregate may not reflect true model capability — run more iterations. |

The label shown in the footer uses the **mean of all per-condition SDs**
across all evals and both conditions.

### Per-condition vs per-eval

Stability is computed and displayed **per condition** (separately for
`without_skill` and `with_skill`), not averaged together. This matters because
the two conditions can behave very differently:

```
eval-2   67% (SD: 0pp) (12/18)   94% (SD: 10pp) (17/18)   +28pp
```

Here `without_skill` was perfectly stable (the model always gave the same
wrong answers), while `with_skill` had some variance. Averaging them into a
single number would hide this.

### TOTAL row stability

The `(SD: Xpp)` on the TOTAL row is **not** derived by averaging the per-eval
standard deviations. Instead, it is computed directly from the sequence of
**overall pass rates** observed in each iteration:

```
# For each iteration i, compute the total pass rate across all evals:
total_rate_i = (sum of passed across all evals) / (sum of total across all evals)

# Then take the sample standard deviation of those totals:
TOTAL SD = stdev([total_rate_1, total_rate_2, ..., total_rate_N]) × 100
```

**Why this is the correct approach:**

Averaging per-eval standard deviations treats each eval as independent, but
they share the same model and run conditions. The TOTAL row represents the
aggregate behaviour of the whole suite, so its SD should be measured at that
same aggregate level — by looking at how much the suite-wide pass rate moved
between iterations.

Averaging per-eval SDs would overestimate the TOTAL SD when evals have
correlated variance (they tend to all do well or all do poorly together), and
underestimate it when individual evals have opposite-direction swings that
happen to cancel when averaged.

---

## Worked example

Three iterations of one eval with 6 assertions:

| Iteration | `without_skill` | `with_skill` |
|---|---|---|
| 1 | 2/6 = 33% | 5/6 = 83% |
| 2 | 3/6 = 50% | 6/6 = 100% |
| 3 | 1/6 = 17% | 4/6 = 67% |

**Aggregate pass rates (pooled counts):**
```
without: (2+3+1)/(6+6+6) = 6/18 = 33%
with:    (5+6+4)/(6+6+6) = 15/18 = 83%
delta:   83% − 33% = +50pp
```

**Standard deviation:**
```
without rates = [0.33, 0.50, 0.17]
  mean   = 0.33
  std_dev = sqrt(((0.33−0.33)² + (0.50−0.33)² + (0.17−0.33)²) / 2)
           = sqrt((0 + 0.0289 + 0.0256) / 2)
           ≈ 0.167
  SD: Xpp  →  0.167 × 100 ≈ 17pp

with rates = [0.83, 1.00, 0.67]
  mean   = 0.83
  std_dev ≈ 0.167
  SD: Xpp  →  ≈ 17pp
```

**Final aggregate row:**
```
eval-1   33% (SD: 17pp) (6/18)   83% (SD: 17pp) (15/18)   +50pp
```

The delta of +50pp is the skill's contribution. The `SD: 17pp` tells you the
model's behaviour varied noticeably between runs — run more iterations if you
need tighter signal.

---

## Rule of thumb

| Situation | Action |
|---|---|
| High delta + stable | The skill clearly helps. Result is trustworthy. |
| High delta + unstable | Promising, but run more iterations to confirm. |
| Low delta + stable | The skill is not helping (or the model already knows). |
| Low delta + unstable | Inconclusive. Check eval quality and model consistency. |
