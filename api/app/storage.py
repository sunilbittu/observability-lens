"""Hourly telemetry rollups and hot/cold retention for ClickHouse."""

from __future__ import annotations

import logging
import os
import re

import clickhouse_connect

log = logging.getLogger("tracemelt.storage")
_TENANT_MAP = "map('tracemelt.tenant.id', coalesce(nullIf(ResourceAttributes['tracemelt.tenant.id'], ''), 'default'))"


def _integer(name: str, default: int, low: int, high: int) -> int:
    value = int(os.environ.get(name, str(default)))
    if not low <= value <= high:
        raise ValueError(f"{name} must be from {low} to {high}")
    return value


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    database = os.environ.get("TRACEMELT_CLICKHOUSE_DB", "otel")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", database):
        raise ValueError("invalid ClickHouse database name")
    engine = os.environ.get("TRACEMELT_TABLE_ENGINE", "MergeTree")
    if engine not in ("MergeTree", "ReplicatedMergeTree"):
        raise ValueError("TRACEMELT_TABLE_ENGINE must be MergeTree or ReplicatedMergeTree")
    ttl_days = _integer("TRACEMELT_TELEMETRY_TTL_DAYS", 90, 1, 3650)
    hot_hours = _integer("TRACEMELT_HOT_HOURS", 24, 1, 24 * 365)
    rollup_days = _integer("TRACEMELT_DOWNSAMPLE_TTL_DAYS", 365, 1, 3650)
    client = clickhouse_connect.get_client(
        host=os.environ.get("TRACEMELT_CLICKHOUSE_HOST", "clickhouse"),
        port=int(os.environ.get("TRACEMELT_CLICKHOUSE_HTTP_PORT", "8123")),
        username=os.environ["TRACEMELT_CLICKHOUSE_USER"],
        password=os.environ["TRACEMELT_CLICKHOUSE_PASSWORD"],
        database=database,
        connect_timeout=5, send_receive_timeout=120,
    )
    watermark = client.query("SELECT now()").result_rows[0][0]

    client.command(f"""
        CREATE TABLE IF NOT EXISTS otel_metrics_gauge_hourly (
            Timestamp DateTime64(9),
            ServiceName String,
            MetricName String,
            ResourceAttributes Map(LowCardinality(String), String),
            ValueSum Float64,
            ValueCount UInt64,
            MinValue Float64,
            MaxValue Float64
        ) ENGINE = {engine}
        ORDER BY (MetricName, ServiceName, Timestamp)
        TTL Timestamp + toIntervalDay({rollup_days})
        SETTINGS storage_policy = 'tiered'
    """)
    client.command(f"""
        CREATE TABLE IF NOT EXISTS otel_metrics_histogram_hourly (
            Timestamp DateTime64(9),
            ServiceName String,
            MetricName String,
            ResourceAttributes Map(LowCardinality(String), String),
            ExplicitBounds Array(Float64),
            Count UInt64,
            Sum Float64,
            BucketCounts Array(UInt64)
        ) ENGINE = {engine}
        ORDER BY (MetricName, ServiceName, ExplicitBounds, Timestamp)
        TTL Timestamp + toIntervalDay({rollup_days})
        SETTINGS storage_policy = 'tiered'
    """)
    client.command("CREATE TABLE IF NOT EXISTS tracemelt_storage_state (name String, value String) "
                   f"ENGINE = {engine} ORDER BY name")
    client.command(f"""
        CREATE MATERIALIZED VIEW IF NOT EXISTS otel_metrics_gauge_hourly_mv TO otel_metrics_gauge_hourly AS
        SELECT toStartOfHour(TimeUnix) AS Timestamp, ServiceName, MetricName,
               {_TENANT_MAP} AS ResourceAttributes,
               sum(Value) AS ValueSum, count() AS ValueCount,
               min(Value) AS MinValue, max(Value) AS MaxValue
        FROM otel_metrics_gauge
        GROUP BY Timestamp, ServiceName, MetricName, ResourceAttributes
    """)
    client.command(f"""
        CREATE MATERIALIZED VIEW IF NOT EXISTS otel_metrics_histogram_hourly_mv TO otel_metrics_histogram_hourly AS
        SELECT toStartOfHour(TimeUnix) AS Timestamp, ServiceName, MetricName,
               {_TENANT_MAP} AS ResourceAttributes,
               ExplicitBounds, sum(Count) AS Count, sum(Sum) AS Sum,
               sumForEach(BucketCounts) AS BucketCounts
        FROM otel_metrics_histogram
        GROUP BY Timestamp, ServiceName, MetricName, ResourceAttributes, ExplicitBounds
    """)

    for kind, select in (
        ("gauge", f"""SELECT toStartOfHour(TimeUnix), ServiceName, MetricName, {_TENANT_MAP},
                      sum(Value), count(), min(Value), max(Value)
                      FROM otel_metrics_gauge WHERE TimeUnix < {{watermark:DateTime64(9)}}
                      GROUP BY 1, 2, 3, 4"""),
        ("histogram", f"""SELECT toStartOfHour(TimeUnix), ServiceName, MetricName, {_TENANT_MAP},
                          ExplicitBounds, sum(Count), sum(Sum), sumForEach(BucketCounts)
                          FROM otel_metrics_histogram WHERE TimeUnix < {{watermark:DateTime64(9)}}
                          GROUP BY 1, 2, 3, 4, 5"""),
    ):
        marker = f"hourly-{kind}-v1"
        exists = client.query("SELECT count() FROM tracemelt_storage_state WHERE name = {name:String}",
                              parameters={"name": marker}).result_rows[0][0]
        if not exists:
            log.info("backfilling hourly %s rollups before %s", kind, watermark)
            client.command(f"INSERT INTO otel_metrics_{kind}_hourly {select}", parameters={"watermark": watermark})
            client.command("INSERT INTO tracemelt_storage_state(name, value) VALUES ({name:String}, {value:String})",
                           parameters={"name": marker, "value": str(watermark)})

    tables = ["otel_logs", "otel_traces", "otel_metrics_gauge", "otel_metrics_sum",
              "otel_metrics_histogram", "otel_metrics_exponential_histogram", "otel_metrics_summary"]
    for table in tables:
        timestamp = "TimeUnix" if table.startswith("otel_metrics_") else "Timestamp"
        client.command(f"ALTER TABLE {table} MODIFY SETTING storage_policy = 'tiered'")
        client.command(f"""ALTER TABLE {table} MODIFY TTL
            {timestamp} + toIntervalHour({hot_hours}) TO VOLUME 'cold',
            {timestamp} + toIntervalDay({ttl_days}) DELETE
        """)
    log.info("hourly rollups and tiered retention are ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
