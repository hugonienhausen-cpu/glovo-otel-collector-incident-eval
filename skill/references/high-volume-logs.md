# Glovo High Volume Logs

## Summary

This is usually caused by one service emitting repeated or noisy logs — error loops, retries, excessive debug/info output, or stack trace floods.

## Step 1 — Build a shortlist of candidate services

Open the **[SRE] Grafana Costs** dashboard (`98eef8fa-421d-4676-9d62-a70a60b799ef`) with these variables:

| Variable      | Value                   |
|---------------|-------------------------|
| `k8s_cluster` | `glovo-services-prod-1` |
| `owner`       | `All`                   |
| `service`     | `All`                   |

Panel Usages:
- `[TOP] Logs by service table` for top service by total log volume — identify the `dh_app`
- `[TOP] Logs by service` for which service spiked above its normal baseline
- `Logs by service` for a broader view across all services

Use this dashboard to build a shortlist of candidate services only. Do not attribute the incident from this dashboard alone — a service that is always high-volume is not necessarily the offender.

## Step 2 — Attribute the offender with a usage query

Run the following query against the `grafanacloud-usage` datasource for each shortlist candidate, replacing `<candidate_service>` with the service name:

```promql
sum by (service_name)(grafanacloud_logs_instance_attributed_bytes_received_per_second{dh_platform="glovo", service_name="<candidate_service>"})
```

Use the incident time window for `from`/`to`. Choose the service with the **largest spike aligned with the incident trigger time**, not the highest absolute baseline volume.

If a service is consistently noisy, treat it as the offender only if it also shows the sharpest incident-correlated increase.

## Step 3 — Isolate the noisy log pattern

Query Loki (`grafanacloud-logs`) for the offending service around the incident window:

```logql
{service_name="<offending_service>", env="prod"}
```

Look for:
- Repeated log bodies or messages
- Exception or stack trace floods
- Retry or error loops
- Unexpected debug or info volume

Identify the repeating log body or pattern driving the volume.

## Suggested fix

Add a new `filter/exclude_custom_logs` processor in the `logs-daemonset` collector config in `g8s-config`:

```yaml
filter/exclude_custom_logs:
  logs:
    exclude:
      match_type: regexp
      resource_attributes:
        - key: dh_app
          value: <offending_service>
      bodies:
        - "<offending_log_pattern>"
```

Then wire it into the `logs/grafana` pipeline processors list:

```yaml
- filter/exclude_custom_logs
```

This is a temporary mitigation. The owning team must provide a permanent fix.

## Page the owning team

Page the owning team with:
- The offending service name
- The noisy log pattern or body
- The incident time window
- A request for root cause and a permanent fix

## Final Note

Summarize the offending service, the noisy log pattern, the collector-side filter applied, and the team paged for a permanent fix.