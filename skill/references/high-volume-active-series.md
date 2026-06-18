# Glovo High Volume Active Series

## Summary

The spike can come from:
- one or more high-cardinality metrics, or
- a deployment or config change that changes exported series identity, or restarts a high-cardinality collector pipeline, causing old and new series to overlap inside Mimir's active window.

Do not assume a single offending service until you rule out deployment-driven changes.

## How to identify the offending metric

Open the **[SRE] Glovo Backend services OTel collectors** dashboard (`bdlvowur8lu68c`) using the variables defined in the skill.

Go to panel **47 — "Highest number of active series per metric name sent by Glovo"**.

This panel lists Glovo-scoped metric names ranked by their share of total active series. Identify the metric at the top.

> Only consider metrics that have the prefix `glovo_*`.

Use the top metric as supporting evidence, not as final root cause attribution. If the increase is proportional across many services, prefer a deployment or config-change hypothesis over a single-service hypothesis.

## Check for deployment-driven cardinality changes

Always check `glovo.incident-changelog` for deployments or config changes affecting:
- `g8s-config`
- OTel collectors
- `backend-ingestion`
- `spanmetrics`
- label or attribute mappings
- metric relabeling or processor changes

If the spike starts near a deployment or config rollout, treat that change as a primary RCA candidate only when it changes exported series identity or restarts a high-cardinality pipeline.

Look specifically for:
- exported series-identity changes such as new labels, changed label values, metric renames, attribute-to-label mappings, or relabeling changes
- collector config reloads or restarts affecting high-cardinality pipelines such as `spanmetrics`
- changes applied broadly across multiple pipelines when they also alter exported metric identity

## Correlate with collector health

Check collector throughput, restart, and OOM panels in **[SRE] Glovo Backend services OTel collectors**.

Use these rules:
- If there are no restarts or OOMs and throughput stays stable, evaluate a pure series-identity rollout as more likely.
- If throughput drops sharply during the spike, treat collector disruption or reload as part of the root cause.
- If the affected pipeline is `spanmetrics`, expect stronger amplification because span metrics are high-cardinality by design (service × span_name × status_code).

## Distinguish the root cause pattern

Use these rules before writing the RCA:

| Pattern                      | Signals                                                                                                                                                                     |
|------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| High-cardinality metrics     | One or more metrics dominate panel 47, impact is concentrated, and there is no matching collector/config deployment.                                                        |
| Deployment-triggered overlap | A collector or config deployment aligns with the spike, collector throughput dips or crashes, and new series overlap with stale old series inside the active-series window. |

Do not conclude a deployment-triggered overlap RCA unless collector throughput drops or a collector restart/reload is confirmed during the spike window.
If exporter or collector throughput drops during the rollout window, prefer the deployment-triggered overlap explanation over a pure metric-cardinality one.

## Suggested fix

Never suggest increasing the alert threshold as the fix. Always suggest fixes that reduce active series.

Choose the fix that matches the classified pattern:

### High-cardinality metrics

Add the offending metric to the `filter/excluded` processor in the `backend-ingestion` collector config in `g8s-config`:

```yaml
filter/excluded:
  error_mode: ignore
  metrics:
    exclude:
      match_type: regexp
      metric_names:
        - <offending_metric_name>
```

### Deployment-triggered overlap

Treat the deployment or collector disruption as the primary fix path. Reference the rollout that changed series identity or triggered the collector reload, and explain that old and new series overlapped within Mimir's active window. Suggest changes that reduce active series, such as removing unnecessary labels or filtering unnecessary metrics.

## Page the owning team

Page the owning team with:
- the incident time window
- the top affected metric
- the matching deployment or config change if present
- whether the spike was classified as high-cardinality metrics or deployment-triggered overlap
- the requested permanent fix

## Final Note

If the incident is deployment-driven, summarize:
1. the rollout or config change
2. the collector or exporter behavior during the spike
3. why old and new series overlapped
4. the top metric only as supporting evidence

Only use the single-metric RCA when deployment and collector evidence do not explain the spike.