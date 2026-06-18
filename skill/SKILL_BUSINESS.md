---
name: business-impact-analysis
description: >-
  Business impact assessment skill for incident investigation. Covers orders
  created, Payments created, and cancellations across all
  Glovo countries using the RTO Core Business Metrics dashboard. Provides
  country and city breakdown to determine if impact is global or localized.
  EXECUTE THIS SKILL WHEN:
  1. A PagerDuty alert mentions drops, lowerage, anomalies, or volume declines in orders or payments.
  2. Alert Urgency: The PagerDuty incident is flagged as High Urgency or P1/P2.
  3. The incident involves a service identified as a dependency for order creation, payments, or logistics (high blast radius).
  4. Monitor Type: The alert comes from a critical server error monitor (5xx) or a client error monitor (4xx) on order-related flows.
  5. Metric Anomalies: There is any sign of drops, lowerage, or volume declines in orders/deliveries.
  6. The incident involves frontend errors, high latency in checkout/search, or UI bugs that prevent users from completing their journey.
metadata:
  tags:
    - business-impact
    - orders
    - cancellations
    - delivery-time
    - grafana
    - Order creation below normal
    - Payment creation below normal
---

## Hard Constraints

**Never violate these regardless of incident severity.**

2. **Grafana Variables Translation.** Replace Grafana's `[$__rate_interval]` with `[1m]` and `* $__interval` with `* 60` to get absolute counts per minute.
3. **METRICS ONLY (NO LOGS, NO RCA):** Business impact is calculated purely through quantitative metrics. **DO NOT** retrieve, query, or analyze logs (Loki) under any circumstances for this skill. Do not investigate the root cause, do not look for 5xx errors, and do not query the changelog or deployments. Stick strictly to quantifying the business impact using the provided PromQL queries.

---

# Business Impact Analysis

## Output Format

**Always end the investigation with exactly this format. No raw JSON. Markdown only.**

### Business Impact Report

**Incident window (UTC):** YYYY-MM-DD HH:MM — YYYY-MM-DD HH:MM
**Impact classification:** Global / Localized (country) / Localized (city) / No significant impact
**Dashboard:** [RTO Core Business Metrics](<deep link with incident timeframe>)

#### Global Summary
*(Thresholds for Orders/Payments: 🟢 OKISH = |delta| <= 3%, 🟡 DEGRADED = 3-15%, 🔴 CRITICAL = >15%)*
*(Thresholds for Cancellations: 🟢 OKISH = delta <= 25%, 🔴 CRITICAL = >25%)*

* **Orders created:** [Emoji] [Delta]%
* **Orders delivered:** [Emoji] [Delta]%
* **Payments created:** [Emoji] [Delta]%
* **Cancellations:** [Emoji] [Delta]%

#### Country Breakdown
*(Only shown for metrics flagged as 🟡 DEGRADED or 🔴 CRITICAL. If the impact is not uniformly global, list at least the Top 4 most affected countries in descending order of impact).*

* **XX** (Severely/Moderately impacted)
    * Orders: [Emoji] [Delta]%
    * Delivered: [Emoji] [Delta]%
    * Payments: [Emoji] [Delta]%
    * Cancellations: [Emoji] [Delta]%

#### Affected Cities
*(Only shown for impacted countries. Ordered by highest volume weight descending.)*

* **XX / City A**
    * [Metric Name]: 🔴 [Delta]% (Weight: …%)

#### Conclusion
* **Scope:** Global / Localized to [countries/cities]
* **Most affected metric:** …

---

## Business Logic Traps

**Mitigation:** Always calculate the `% of Country Vol.` (Weight). Ignore cities that represent less than 2% of the country's total volume.
**Mitigation:** If the overall traffic pattern looks uniformly different across ALL metrics but error rates (checked via SRE dashboards) are normal, note this anomaly in the conclusion.
**Mitigation:** **Trust the query provided.** Focus entirely on the % delta between the incident window and the baseline. Do not search for alternative metric names.

---

## Dashboard Reference & Critical Queries

**`[RTO] Core Business Metrics`** (uid=`adl2w6jlbc4cga`)

- `Orders Created` (`id:panel-79`)
-
- `Orders Delivered` (`id:panel-44`)
-
- `Payments Created` (`id:panel-46`)
-
- `Orders cancelled` (`id:panel-48`)

**If the incident is explicitly identified as Web-platform only, add platform="web":**
`sum(increase(glovo_order_created{env="prod",instance!="", role="active", platform="web"}[<WINDOW>]))`

---

## Investigation Workflow

### Phase 1 — Global Overview

1. Collect the incident **timeframe** from the user (convert to UTC) and calculate the **duration window** in minutes.
2. For each of the base queries (apply the `platform="web"` label to the orders created query if the incident affects only Web):
    - Query the **incident window** (`from` to `to`) via MCP using the duration in the `<WINDOW>` placeholder.
    - Query the **baseline window** (shift MCP tool timestamps back by exactly 7 days).
3. Compute the **Delta (%)** for each metric: `((incident - baseline) / baseline) * 100`.
4. Flag metrics based on these specific thresholds:
    - **Orders & Payments:** Flag as DEGRADED or CRITICAL if **|delta| > 3%** (Reminder: a DECREASE is negative).
    - **Cancellations:** Normal operational variance is between 5% and 15%. **ONLY** flag as impacted (CRITICAL) if the delta (INCREASE) is **> 25%**.

### Phase 2 — Country Breakdown (Drill-down 1)

**Execute this phase UNLESS the global metric impact is negligible (based on the Phase 1 thresholds).**

1. Re-run the flagged metric's PromQL, appending the grouping by country.
   *Example:* `sum by (countrycode) (increase(glovo_order_created{env="prod",instance!="", role="active"}[<WINDOW>]))`
   *(Ensure `platform="web"` is included if evaluating a web-only incident).*
2. Compute incident, baseline, and delta for each country.
3. **Global Uniformity Check:** If the % delta drop is nearly identical across all countries, classify the impact as strictly "Global" and skip listing individual countries.
4. **Top Affected Ordering:** If the impact is not uniform, you MUST list at least the **Top 4 most affected countries** sorted in descending order of impact (highest % drop first).
5. Classify each listed country (Apply the `> 25%` rule for cancellations, and the `3-15%` / `> 15%` rules for orders/payments).
6. **PRUNE** raw data from context, retaining only the classifications.

### Phase 3 — City Drill-down (Drill-down 2)

**Only execute for countries classified as severely or moderately impacted.**

1. For each impacted country, execute EXACTLY ONE query grouped by `citycode` by injecting `countrycode="<CODE>"` into the metric selector.
   *Example:* `sum by (citycode) (increase(glovo_order_created{countrycode="ES",env="prod",instance!="", role="active"}[<WINDOW>]))`
2. Calculate the **Weight (% of Country Vol.)** for the affected cities to prevent noise traps.
3. Keep only the top affected cities that represent meaningful business volume.
4. **PRUNE** raw data from context.

### Phase 4 — Generate Report

Compile all retained findings into the exact markdown structure defined in the **Output Format** section. Do not include intermediate reasoning or raw data.