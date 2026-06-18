---
name: glovo.incident-otel-collector
description: "Use when investigating incidents related to OpenTelemetry collectors, including 'Glovo High Volume Active Series' and 'Glovo High Volume Logs'."
metadata:
  tags:
    - platform
---

# OTel Collector Incident Router

## Dashboards

### [SRE] Glovo Backend services OTel collectors
**UID:** `bdlvowur8lu68c`
**Use for:** identifying offending metrics, collector throughput, scaling, and processor health.

Pin these variables when opening:

| Variable        | Value                           |
|-----------------|---------------------------------|
| `cluster`       | `glovo-services-prod-1`         |
| `stack`         | `opentelemetry-collectors`      |
| `namespace`     | `opentelemetry-operator-system` |
| `otelcol_stack` | `All`                           |
| `receiver`      | `All`                           |
| `processor`     | `All`                           |
| `exporter`      | `All`                           |

Default time range: `now-30m` to `now`. Widen to cover the PagerDuty trigger time if the spike started earlier.

### [SRE] Grafana Costs
**UID:** `98eef8fa-421d-4676-9d62-a70a60b799ef`
**Use for:** identifying log-heavy services when a collector incident may be driven by noisy logs.

Pin these variables when opening:

| Variable      | Value                   |
|---------------|-------------------------|
| `k8s_cluster` | `glovo-services-prod-1` |
| `owner`       | `All`                   |
| `service`     | `All`                   |

Default time range: `now-7d` to `now` for trend context.

## Known incident classes

| Incident class                    | Reference                                                                            |
|-----------------------------------|--------------------------------------------------------------------------------------|
| `Glovo High Volume Active Series` | [references/high-volume-active-series.md](./references/high-volume-active-series.md) |
| `Glovo High Volume Logs`          | [references/high-volume-logs.md](./references/high-volume-logs.md)                   |

If no match is found, use the dashboards above as the starting point and apply the same triage principles: identify the offending metric or log producer, suggest a collector-side filter, and escalate to the owning team.

For `Glovo High Volume Active Series`, always correlate the spike with `glovo.incident-changelog` before concluding the RCA.