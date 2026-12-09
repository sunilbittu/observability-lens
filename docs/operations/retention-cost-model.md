# Retention cost model

!!! warning "Status: prototype"
    The byte sizes below were measured on one development stack with synthetic
    demo traffic. Real compression depends on your attributes and payloads.
    Re-measure on your own data before you size storage.

This page explains how to estimate storage for the retention windows you set.
It gives a formula and the measurement query. It does not quote prices: use your
provider's current per-GB rates.

## Measure your own bytes per row

```bash
docker compose exec clickhouse clickhouse-client --user "$TRACEMELT_CLICKHOUSE_USER" \
  --password "$TRACEMELT_CLICKHOUSE_PASSWORD" -q "
SELECT table, sum(rows) AS rows, sum(data_compressed_bytes) AS compressed,
       round(compressed / rows, 1) AS bytes_per_row
FROM system.parts WHERE database = 'otel' AND active
GROUP BY table HAVING rows > 1000 FORMAT TSV"
```

Expected output: one line per table with row count, compressed bytes and
compressed bytes per row.

Sample from the development stack (compressed, one replica):

| Table | Compressed bytes per row |
| --- | --- |
| `otel_traces` | 37 |
| `otel_logs` | 27 |
| `otel_metrics_histogram` | 10 |
| `otel_metrics_gauge` | 5 |
| `otel_metrics_sum` | 3 |
| `otel_metrics_gauge_hourly` | 14 |

Compression is high here because demo data is repetitive. Plan with 3 to 10
times these figures until you have measured production traffic.

## Formula

For each signal:

```text
raw_bytes   = rows_per_day x bytes_per_row x raw_retention_days
rollup_bytes = series x 24 x bytes_per_rollup_row x rollup_retention_days
stored      = (raw_bytes + rollup_bytes) x replicas
```

- `replicas` is `highAvailability.clickhouseReplicas` (each replica stores a full
  copy), or 1 for the single-node stack.
- Rollups are small next to raw data. They are what keeps 90 day and 365 day
  views affordable after raw rows expire.
- Tail sampling at `TRACEMELT_TAIL_SAMPLE_PERCENT` below 100 scales the trace
  term by `error_rate + slow_rate + money_path_rate + percent x remainder`.

## Where the money goes

| Lever | Setting | Effect |
| --- | --- | --- |
| Raw retention | `TRACEMELT_TELEMETRY_TTL_DAYS` (90) | Linear in raw bytes. |
| Rollup retention | `TRACEMELT_DOWNSAMPLE_TTL_DAYS` (365) | Small, linear in series count. |
| Hot window | `TRACEMELT_HOT_HOURS` | Hours on local disk before data moves to the cold volume. |
| Trace baseline | `TRACEMELT_TAIL_SAMPLE_PERCENT` | Cuts successful-trace volume. |
| Series quota | per-tenant `max_metric_series` | Bounds metric cardinality, the main driver of metric cost. |

Local disk is billed at block-storage rates. The cold volume is where object
storage rates apply, as configured in `deploy/clickhouse/tiering.xml`. Moving
raw data to the cold volume lowers the per-GB rate but raises read latency for
queries that reach back past the hot window.

## Worked example

Assume 200 million spans per day, 37 bytes per compressed span row, 30 raw days,
a 3-replica HA cluster and 100% trace retention:

```text
200e6 x 37 B x 30 d = 222 GB per replica, 666 GB across three replicas
```

At 10% baseline sampling with a 2% error and 1% money-path rate, retained spans
are roughly 12% of the total, or about 80 GB across the cluster.

## Related

- [Scaling, sampling and retention](scaling.md)
- [Configuration reference](../reference/configuration.md)
