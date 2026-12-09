"""Telemetry measurement and evaluation for Postgres-backed alert rules."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import signal as os_signal
import sys
import threading
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from . import alert_state, db, webhook

log = logging.getLogger("tracemelt.alerts")

SIGNALS = (
    "log_count", "error_spans", "metric_avg", "metric_percentage",
    "histogram_avg", "histogram_quantile",
)
METRIC_SIGNALS = {"metric_avg", "metric_percentage", "histogram_avg", "histogram_quantile"}
COMPARATORS = {
    ">": lambda value, threshold: value > threshold,
    ">=": lambda value, threshold: value >= threshold,
    "<": lambda value, threshold: value < threshold,
    "<=": lambda value, threshold: value <= threshold,
}
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_ATTRIBUTE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,199}$")


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    name: str
    signal: str
    comparator: str
    threshold: float
    window_seconds: int
    cooldown_seconds: int
    service: str = ""
    tenant: str = "default"
    search: str = ""
    severity: str = ""
    metric: str = ""
    denominator_metric: str = ""
    webhook_url: str = ""
    group_by: tuple[str, ...] = ()
    quantile: float = 0.95
    for_seconds: int = 0


@dataclass(frozen=True)
class Measurement:
    labels: dict[str, str]
    value: float
    samples: int

    @property
    def key(self) -> str:
        return json.dumps(self.labels, sort_keys=True, separators=(",", ":"))


def validate_rule(raw: dict[str, Any]) -> Rule:
    unknown = set(raw) - set(Rule.__dataclass_fields__)
    if unknown:
        raise RuleError(f"unknown field {sorted(unknown)[0]}")
    try:
        if "group_by" in raw:
            raw = {**raw, "group_by": tuple(raw["group_by"])}
        rule = Rule(**raw)
    except (TypeError, ValueError) as exc:
        raise RuleError(str(exc)) from exc
    if not isinstance(rule.name, str) or not _NAME.match(rule.name):
        raise RuleError("name must be 1 to 64 characters of a-z, 0-9, dot, dash or underscore")
    if rule.signal not in SIGNALS:
        raise RuleError(f"signal must be one of {', '.join(SIGNALS)}")
    if rule.comparator not in COMPARATORS:
        raise RuleError("comparator must be one of >, >=, <, <=")
    if isinstance(rule.threshold, bool) or not isinstance(rule.threshold, (int, float)) or not math.isfinite(rule.threshold):
        raise RuleError("threshold must be a finite number")
    for field, low, high in (
        ("window_seconds", 10, 86400),
        ("cooldown_seconds", 0, 604800),
        ("for_seconds", 0, 86400),
    ):
        value = getattr(rule, field)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise RuleError(f"{field} must be a whole number from {low} to {high}")
    for field in ("service", "search", "severity", "metric", "denominator_metric", "webhook_url"):
        value = getattr(rule, field)
        if not isinstance(value, str) or len(value) > 500:
            raise RuleError(f"{field} must be text of at most 500 characters")
    if not isinstance(rule.tenant, str) or not _NAME.fullmatch(rule.tenant):
        raise RuleError("tenant must be a valid tenant id")
    metric_signals = {"metric_avg", "metric_percentage", "histogram_avg", "histogram_quantile"}
    if rule.signal in metric_signals and not rule.metric:
        raise RuleError(f"{rule.signal} needs a metric name")
    if rule.signal not in metric_signals and rule.metric:
        raise RuleError("metric is only used by metric signals")
    if rule.signal == "metric_percentage" and not rule.denominator_metric:
        raise RuleError("metric_percentage needs a denominator metric name")
    if rule.signal != "metric_percentage" and rule.denominator_metric:
        raise RuleError("denominator_metric is only used by metric_percentage")
    if rule.signal != "log_count" and (rule.search or rule.severity):
        raise RuleError("search and severity are only used by log_count")
    if not isinstance(rule.group_by, tuple) or len(rule.group_by) > 3:
        raise RuleError("group_by must contain at most three attribute names")
    if len(set(rule.group_by)) != len(rule.group_by) or any(
            not isinstance(key, str) or not _ATTRIBUTE.fullmatch(key) for key in rule.group_by):
        raise RuleError("group_by contains an invalid or duplicate attribute name")
    if isinstance(rule.quantile, bool) or not isinstance(rule.quantile, (int, float)) or not 0 < rule.quantile < 1:
        raise RuleError("quantile must be between 0 and 1")
    return rule


def parse_rules(text: str) -> list[Rule]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise RuleError(f"rules file is not valid TOML: {exc}") from exc
    rules, seen = [], set()
    for i, raw in enumerate(data.get("rule", []), start=1):
        try:
            rule = validate_rule(raw)
        except RuleError as exc:
            raise RuleError(f"rule {i} ({raw.get('name', 'unnamed')}): {exc}") from exc
        if rule.name in seen:
            raise RuleError(f"rule {i} ({rule.name}): duplicate name")
        seen.add(rule.name)
        rules.append(rule)
    return rules


def _group_expressions(rule: Rule, table: str) -> tuple[list[str], dict[str, Any]]:
    attribute = {
        "otel_logs": "LogAttributes",
        "otel_traces": "SpanAttributes",
        "otel_metrics_gauge": "MetricAttributes",
        "otel_metrics_histogram": "MetricAttributes",
    }[table]
    expressions, parameters = [], {}
    for index, key in enumerate(rule.group_by):
        parameter = f"group_{index}"
        parameters[parameter] = key
        if key == "service" or key == "service.name":
            expression = "ServiceName"
        else:
            expression = (f"if({attribute}[{{{parameter}:String}}] != '', "
                          f"{attribute}[{{{parameter}:String}}], ResourceAttributes[{{{parameter}:String}}])")
        expressions.append(f"{expression} AS label_{index}")
    return expressions, parameters


def _finish_query(select: str, source: str, where: str, rule: Rule) -> str:
    groups = [f"label_{i}" for i in range(len(rule.group_by))]
    return select + " FROM " + source + " WHERE " + where + (" GROUP BY " + ", ".join(groups) if groups else "") + " LIMIT 10000"


def _query(rule: Rule) -> tuple[str, dict[str, Any]]:
    parameters: dict[str, Any] = {
        "window": rule.window_seconds, "service": rule.service, "search": rule.search,
        "severity": rule.severity, "metric": rule.metric, "denominator_metric": rule.denominator_metric,
        "tenant": rule.tenant,
    }
    common = """({service:String} = '' OR ServiceName = {service:String})
        AND coalesce(nullIf(ResourceAttributes['tracemelt.tenant.id'], ''), 'default') = {tenant:String}"""
    if rule.signal in ("log_count", "error_spans"):
        table = "otel_logs" if rule.signal == "log_count" else "otel_traces"
        groups, group_parameters = _group_expressions(rule, table)
        parameters.update(group_parameters)
        select = "SELECT " + (", ".join(groups) + ", " if groups else "") + "toFloat64(count()) AS value, count() AS samples"
        if rule.signal == "log_count":
            where = f"""Timestamp >= now() - toIntervalSecond({{window:UInt32}}) AND {common}
                AND ({{search:String}} = '' OR positionCaseInsensitive(Body, {{search:String}}) > 0)
                AND ({{severity:String}} = '' OR upper(SeverityText) = upper({{severity:String}}))"""
        else:
            where = f"""Timestamp >= now() - toIntervalSecond({{window:UInt32}}) AND {common}
                AND lower(StatusCode) IN ('error', 'status_code_error')"""
        return _finish_query(select, table, where, rule), parameters

    table = "otel_metrics_histogram" if rule.signal.startswith("histogram_") else "otel_metrics_gauge"
    groups, group_parameters = _group_expressions(rule, table)
    parameters.update(group_parameters)
    prefix = "SELECT " + (", ".join(groups) + ", " if groups else "")
    where = f"TimeUnix >= now() - toIntervalSecond({{window:UInt32}}) AND {common}"
    if rule.signal == "metric_percentage":
        where += " AND MetricName IN ({metric:String}, {denominator_metric:String})"
        value = """if(numerator_samples > 0 AND denominator > 0, 100 * numerator / denominator, 0),
            if(numerator_samples > 0 AND denominator > 0, least(numerator_samples, denominator_samples), 0)"""
        outer_groups = [f"label_{i}" for i in range(len(rule.group_by))]
        select = "SELECT " + (", ".join(outer_groups) + ", " if outer_groups else "") + value
        source = """(SELECT """ + (", ".join(groups) + ", " if groups else "") + """
            avgIf(Value, MetricName = {metric:String}) AS numerator,
            countIf(MetricName = {metric:String}) AS numerator_samples,
            avgIf(Value, MetricName = {denominator_metric:String}) AS denominator,
            countIf(MetricName = {denominator_metric:String}) AS denominator_samples
            FROM otel_metrics_gauge WHERE """ + where + (" GROUP BY " + ", ".join(groups) if groups else "") + ")"
        return select + " FROM " + source, parameters

    where += " AND MetricName = {metric:String}"
    if rule.signal == "metric_avg":
        select = prefix + "avg(Value) AS value, count() AS samples"
    else:
        select = prefix + "if(sum(Count) > 0, sum(Sum) / sum(Count), 0) AS value, sum(Count) AS samples"
    return _finish_query(select, table, where, rule), parameters


def _histogram_quantile(bounds: list[float], counts: list[int | float], quantile: float) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    target = total * quantile
    cumulative = 0.0
    for index, count in enumerate(counts):
        previous = cumulative
        cumulative += count
        if cumulative < target or count <= 0:
            continue
        fraction = (target - previous) / count
        if index == 0:
            if not bounds:
                return 0.0
            upper = bounds[0]
            lower = 0.0 if upper >= 0 else upper - 1.0
        elif index < len(bounds):
            lower, upper = bounds[index - 1], bounds[index]
        else:
            return float(bounds[-1]) if bounds else 0.0
        return float(lower + (upper - lower) * fraction)
    return float(bounds[-1]) if bounds else 0.0


class Store:
    def __init__(self, client):
        self.client = client

    def measure(self, rule: Rule) -> list[Measurement]:
        if rule.signal == "histogram_quantile":
            return self._measure_quantile(rule)
        sql, parameters = _query(rule)
        rows = self.client.query(sql, parameters=parameters).result_rows
        width = len(rule.group_by)
        return [Measurement(
            labels={key: str(row[i]) for i, key in enumerate(rule.group_by)},
            value=float(row[width]) if row[width + 1] else 0.0,
            samples=int(row[width + 1]),
        ) for row in rows]

    def _measure_quantile(self, rule: Rule) -> list[Measurement]:
        groups, parameters = _group_expressions(rule, "otel_metrics_histogram")
        parameters.update({"window": rule.window_seconds, "service": rule.service,
                           "metric": rule.metric, "tenant": rule.tenant})
        select = "SELECT " + (", ".join(groups) + ", " if groups else "") + """
            ExplicitBounds, BucketCounts, Count FROM otel_metrics_histogram
            WHERE TimeUnix >= now() - toIntervalSecond({window:UInt32})
              AND MetricName = {metric:String}
              AND ({service:String} = '' OR ServiceName = {service:String})
              AND coalesce(nullIf(ResourceAttributes['tracemelt.tenant.id'], ''), 'default') = {tenant:String}
            ORDER BY TimeUnix DESC LIMIT 10000"""
        result = self.client.query(select, parameters=parameters).result_rows
        grouped: dict[tuple[str, ...], dict[str, Any]] = {}
        for row in result:
            labels = tuple(str(value) for value in row[:len(groups)])
            bounds = [float(value) for value in row[len(groups)]]
            counts = [float(value) for value in row[len(groups) + 1]]
            if len(counts) != len(bounds) + 1:
                raise ValueError("histogram bucket counts do not match explicit bounds")
            if labels not in grouped:
                grouped[labels] = {"bounds": bounds, "counts": [0.0] * len(counts), "samples": 0}
            aggregate = grouped[labels]
            if aggregate["bounds"] != bounds:
                raise ValueError("histogram quantile requires identical bucket bounds within each series")
            aggregate["counts"] = [a + b for a, b in zip(aggregate["counts"], counts)]
            aggregate["samples"] += int(row[len(groups) + 2])
        return [Measurement(
            labels=dict(zip(rule.group_by, labels)),
            value=_histogram_quantile(item["bounds"], item["counts"], rule.quantile),
            samples=item["samples"],
        ) for labels, item in grouped.items()]


def describe(rule: Rule, value: float, labels: dict[str, str] | None = None) -> str:
    what = {
        "log_count": "log records",
        "error_spans": "failed spans",
        "metric_avg": f"average of {rule.metric}",
        "metric_percentage": f"percentage of {rule.metric} in {rule.denominator_metric}",
        "histogram_avg": f"histogram average of {rule.metric}",
        "histogram_quantile": f"p{rule.quantile * 100:g} of {rule.metric}",
    }[rule.signal]
    unit = "%" if rule.signal == "metric_percentage" else ""
    scope = f" for {rule.service}" if rule.service else ""
    series = ", ".join(f"{key}={value}" for key, value in sorted((labels or {}).items()))
    if series:
        scope += (" " if scope else " for ") + series
    return f"{rule.name}: {what}{scope} is {value:g}{unit}, which is {rule.comparator} {rule.threshold:g}{unit} over {rule.window_seconds}s"


def evaluate(rule: Rule, store, state) -> dict[str, str]:
    results = {}
    for measurement in store.measure(rule):
        if rule.signal in METRIC_SIGNALS and measurement.samples == 0:
            results[measurement.key] = "no_data"
            continue
        breached = COMPARATORS[rule.comparator](measurement.value, rule.threshold)
        results[measurement.key] = state.apply(rule, measurement, breached)
    return results or {"": "no_data"}


def run_once(rules: list[tuple[str, Rule]], store, state) -> dict[str, dict[str, str]]:
    results = {}
    for rule_id, rule in rules:
        started = time.monotonic()
        try:
            results[rule.name] = evaluate(rule, store, state.for_rule(rule_id))
        except Exception as exc:
            results[rule.name] = {"": "error"}
            log.error("rule %s failed to evaluate: %s", rule.name, str(exc)[:300])
        log.info("rule %s evaluated in %.2fs: %s", rule.name, time.monotonic() - started, results[rule.name])
    return results


def make_deliver(allowed: frozenset[str], private: frozenset[str]):
    def deliver(url: str, payload: dict) -> tuple[str, str]:
        try:
            destination = webhook.check(url, allowed, private)
        except webhook.Blocked as exc:
            return "blocked", str(exc)
        return webhook.send(destination, payload)
    return deliver


def _hosts(name: str) -> frozenset[str]:
    return frozenset(h.strip().lower() for h in os.environ.get(name, "").split(",") if h.strip())


def _client():
    import clickhouse_connect
    return clickhouse_connect.get_client(
        host=os.environ["TRACEMELT_CLICKHOUSE_HOST"],
        port=int(os.environ.get("TRACEMELT_CLICKHOUSE_HTTP_PORT", "8123")),
        username=os.environ["TRACEMELT_CLICKHOUSE_ALERT_USER"],
        password=os.environ["TRACEMELT_CLICKHOUSE_ALERT_PASSWORD"],
        database=os.environ["TRACEMELT_CLICKHOUSE_DB"],
        connect_timeout=5, send_receive_timeout=15)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    db.migrate()
    interval = max(5, int(os.environ.get("TRACEMELT_ALERT_INTERVAL_SECONDS", "30")))
    state = alert_state.PostgresState()
    deliver = make_deliver(_hosts("TRACEMELT_WEBHOOK_ALLOWED_HOSTS"), _hosts("TRACEMELT_WEBHOOK_PRIVATE_HOSTS"))
    stop = threading.Event()
    os_signal.signal(os_signal.SIGTERM, lambda *_: stop.set())
    os_signal.signal(os_signal.SIGINT, lambda *_: stop.set())

    def delivery_loop():
        while not stop.is_set():
            try:
                delivered = alert_state.deliver_pending(deliver)
                if delivered:
                    log.info("processed %d outbox notifications", delivered)
            except Exception as exc:
                log.error("outbox pass failed: %s", str(exc)[:300])
            stop.wait(2)

    threading.Thread(target=delivery_loop, name="alert-outbox", daemon=True).start()
    store = None
    while not stop.is_set():
        started = time.monotonic()
        try:
            if store is None:
                store = Store(_client())
            run_once(state.rules(), store, state)
        except Exception as exc:
            store = None
            log.error("evaluation pass failed: %s", str(exc)[:300])
        stop.wait(max(1.0, interval - (time.monotonic() - started)))
    stop.set()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
