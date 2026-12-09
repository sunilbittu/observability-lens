# Alert rules and delivery

!!! warning "Status: prototype"
    Rules, incidents, silences and delivery state live in Postgres. Histogram
    percentiles are bucket estimates, not raw-sample quantiles.

Operators and admins can manage alerting in the **Alerts** view or through
`/api/rules`, `/api/silences` and `/api/outbox`. Changes take effect on the next
evaluation pass; no restart is needed. Every mutation is audited.

`deploy/alerts/rules.toml` is imported by `db-init` only when the rules table is
empty. It is not watched and editing it after bootstrap has no effect.

## Rule fields

```json
{
  "name": "payments-latency",
  "signal": "histogram_quantile",
  "service": "payments",
  "metric": "checkout.latency",
  "quantile": 0.95,
  "group_by": ["service", "host.name"],
  "comparator": ">",
  "threshold": 250,
  "window_seconds": 300,
  "for_seconds": 60,
  "cooldown_seconds": 300,
  "webhook_url": "https://hooks.example.com/tracemelt"
}
```

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Unique; 1–64 lowercase letters, digits, dot, dash or underscore. |
| `signal` | yes | One of the six signals below. |
| `comparator` | yes | `>`, `>=`, `<` or `<=`. |
| `threshold` | yes | Finite number compared with each measured series. |
| `window_seconds` | yes | Lookback window, 10–86400 seconds. |
| `cooldown_seconds` | yes | Minimum time between notifications for a series, 0–604800 seconds. |
| `service` | no | Restrict the measurement to one `service.name`. |
| `tenant` | no | Tenant to measure; default `default`. Non-admin operators can only use their own tenant IDs. |
| `group_by` | no | Up to three distinct attribute names. `service` and `service.name` use the normalized service column; other keys read signal then resource attributes. |
| `for_seconds` | no | How long a new breach must remain present before firing. Default `0`. |
| `webhook_url` | no | Allowlisted destination for firing and resolution JSON. |
| `metric` | metric signals | Gauge or histogram metric name. |
| `denominator_metric` | percentage only | Denominator gauge for `metric_percentage`. |
| `quantile` | histogram quantile only | Value strictly between 0 and 1; default `0.95`. |
| `search`, `severity` | log count only | Case-insensitive body substring and severity text. |

## Signals

| Signal | Measured value |
|---|---|
| `log_count` | Matching log records in the window. |
| `error_spans` | Spans with an error status. |
| `metric_avg` | Average of gauge data points. Not a rate or percentile. |
| `metric_percentage` | `100 × avg(metric) / avg(denominator_metric)`, with each gauge averaged independently. |
| `histogram_avg` | `sum(histogram Sum) / sum(histogram Count)` across the series and window. |
| `histogram_quantile` | Aggregated histogram bucket quantile with linear interpolation. |

Without `group_by`, a rule has one series whose key is `{}`. With grouping, each
distinct label set has its own pending/firing state, cooldown, history and
notification stream. Attribute names and values are query parameters, never SQL
text. A pass is capped at 10,000 measured rows or series.

Histogram quantiles require identical explicit bucket boundaries within a
series. Changing boundaries in one aggregation bucket returns an error for that
rule/query instead of inventing a distribution. Values above the highest finite
bucket clamp to its upper bound; histogram quantiles therefore cannot describe
the magnitude of an overflow outlier.

Metric signals with no samples report `no_data`, including when using `<`.
Missing data never satisfies a threshold. If a previously grouped series
disappears completely, its old state is retained rather than automatically
resolved.

## State, deduplication and resolution

A new breach can be `pending` during `for_seconds`, then becomes `firing`.
Repeated evaluations do not create duplicate incident transitions. A positive
cooldown also acts as a reminder interval while the breach remains active; `0`
means no reminders for an active incident.

When the same series next measures below the threshold, the state becomes `ok`
and a `resolved` event is queued. Rule edits reset that rule's incident states.
Disabling a rule stops evaluation but does not emit resolutions. Missing data
does not resolve an incident.

An active silence suppresses firing and resolution notifications while state
continues to update. A silence can match a rule, canonical series key and/or
service; unspecified fields match everything. It has explicit start and end
times. When it expires, an active breach can notify on a later pass.

## Durable webhooks

The incident event and its outbox row are inserted in one Postgres transaction.
The independent delivery loop runs separately from measurement, so a slow
webhook does not delay rule evaluation. Multiple alert workers use advisory and
row locks to coordinate.

- A `2xx` response marks the outbox item `delivered`.
- A network error, timeout or non-`2xx` response records the attempt and retries
  with exponential backoff from 5 seconds, capped at one hour.
- Blocked destinations are marked `blocked` and are not retried.
- Every payload has a stable `notification_id`. A receiver must deduplicate on
  it because a crash after receiving a request but before recording the response
  can cause a legitimate retry.

Payloads include `status: firing` or `resolved`, rule configuration, value,
series labels, timestamp and human-readable text. Delivery attempts appear in
history; pending attempts and errors appear in the outbox view.

Webhook egress retains the Phase 1 controls: an explicit host allowlist, public
IP addresses unless a host is explicitly allowed as private, no redirects, and
connection pinning to the checked address. Loopback, link-local, multicast,
unspecified and reserved addresses are always refused.

## Remaining limitations

- No counter rates, general PromQL-style expressions, anomaly detection or
  notification integrations beyond JSON webhooks.
- No per-series no-data timeout or automatic stale-series cleanup.
- Silence matching uses exact canonical series keys; there is no label regexp.
- Audit history records rule mutations, not every evaluation.
- Outbox retries have no maximum age; disable a rule or correct its destination
  to stop unwanted pending work.
