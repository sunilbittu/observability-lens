"""Unit tests for telemetry alert evaluation and webhook egress controls."""

import socket

import pytest

from app import alerts, webhook

ALLOWED = frozenset({"hooks.example.com", "webhook-sink", "169.254.169.254", "localhost", "10.0.0.5", "[::1]", "::1"})
PRIVATE = frozenset({"webhook-sink"})


def resolver(*addresses):
    def resolve(host, port, type=None):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    return resolve


def blocked(url, *addresses, allowed=ALLOWED, private=PRIVATE):
    with pytest.raises(webhook.Blocked) as info:
        webhook.check(url, allowed, private, resolve=resolver(*addresses))
    return str(info.value)


def test_public_allowlisted_host_is_accepted_and_pinned():
    d = webhook.check("https://hooks.example.com/services/T1?x=1", ALLOWED, PRIVATE, resolve=resolver("93.184.216.34"))
    assert (d.host, d.ip, d.port, d.tls, d.path) == ("hooks.example.com", "93.184.216.34", 443, True, "/services/T1?x=1")


def test_host_not_on_allowlist_is_blocked_before_resolving():
    def never(*a, **k):
        raise AssertionError("resolved a host that is not allowlisted")
    with pytest.raises(webhook.Blocked, match="allowlist"):
        webhook.check("https://evil.example.net/", ALLOWED, PRIVATE, resolve=never)


def test_empty_allowlist_blocks_everything():
    assert "allowlist" in blocked("https://hooks.example.com/", "93.184.216.34", allowed=frozenset())


@pytest.mark.parametrize("url,address,reason", [
    ("http://169.254.169.254/latest/meta-data/", "169.254.169.254", "link-local"),
    ("http://hooks.example.com/", "169.254.169.254", "link-local"),
    ("http://localhost/", "127.0.0.1", "loopback"),
    ("http://hooks.example.com/", "127.0.0.1", "loopback"),
    ("http://[::1]/", "::1", "loopback"),
    ("http://hooks.example.com/", "::ffff:127.0.0.1", "loopback"),
    ("http://hooks.example.com/", "::ffff:169.254.169.254", "link-local"),
    ("http://10.0.0.5/", "10.0.0.5", "private"),
    ("http://hooks.example.com/", "10.1.2.3", "private"),
    ("http://hooks.example.com/", "172.16.0.9", "private"),
    ("http://hooks.example.com/", "192.168.1.1", "private"),
    ("http://hooks.example.com/", "fd00::1", "private"),
    ("http://hooks.example.com/", "fe80::1", "link-local"),
    ("http://hooks.example.com/", "0.0.0.0", "reserved"),
    ("http://hooks.example.com/", "224.0.0.1", "reserved"),
])
def test_non_public_addresses_are_blocked(url, address, reason):
    assert reason in blocked(url, address)


def test_one_bad_address_among_several_blocks_the_host():
    assert "loopback" in blocked("https://hooks.example.com/", "93.184.216.34", "127.0.0.1")


def test_private_host_list_allows_private_but_never_loopback_or_metadata():
    d = webhook.check("http://webhook-sink:8080/alerts", ALLOWED, PRIVATE, resolve=resolver("172.25.0.7"))
    assert (d.ip, d.port, d.tls) == ("172.25.0.7", 8080, False)
    assert "loopback" in blocked("http://webhook-sink:8080/", "127.0.0.1")
    assert "link-local" in blocked("http://webhook-sink:8080/", "169.254.169.254")


@pytest.mark.parametrize("url,reason", [
    ("ftp://hooks.example.com/", "scheme"),
    ("file:///etc/passwd", "scheme"),
    ("gopher://hooks.example.com/", "scheme"),
    ("https://user:pw@hooks.example.com/", "credentials"),
    ("https:///path", "no host"),
    ("https://hooks.example.com:99999/", "malformed"),
])
def test_bad_urls_are_blocked(url, reason):
    assert reason in blocked(url, "93.184.216.34")


def test_unresolvable_host_is_blocked():
    def fail(*a, **k):
        raise socket.gaierror("no such host")
    with pytest.raises(webhook.Blocked, match="does not resolve"):
        webhook.check("https://hooks.example.com/", ALLOWED, PRIVATE, resolve=fail)


GOOD = '''
[[rule]]
name = "payments-failed-spans"
signal = "error_spans"
service = "payments"
comparator = ">"
threshold = 5
window_seconds = 60
cooldown_seconds = 300
webhook_url = "https://hooks.example.com/x"
group_by = ["service", "host.name"]
for_seconds = 30
'''


def test_parses_a_valid_per_series_rule():
    (rule,) = alerts.parse_rules(GOOD)
    assert (rule.name, rule.signal, rule.threshold, rule.window_seconds) == ("payments-failed-spans", "error_spans", 5, 60)
    assert rule.group_by == ("service", "host.name") and rule.for_seconds == 30


def test_parses_histogram_rules():
    average = GOOD.replace('signal = "error_spans"', 'signal = "histogram_avg"\nmetric = "request.duration"')
    quantile = GOOD.replace('signal = "error_spans"', 'signal = "histogram_quantile"\nmetric = "request.duration"\nquantile = 0.99')
    assert alerts.parse_rules(average)[0].metric == "request.duration"
    assert alerts.parse_rules(quantile)[0].quantile == 0.99


def test_empty_file_means_no_rules():
    assert alerts.parse_rules("") == []


@pytest.mark.parametrize("change,message", [
    ('signal = "error_spans"|signal = "metric_p95"', "signal must be one of"),
    ('comparator = ">"|comparator = "!="', "comparator must be one of"),
    ("threshold = 5|threshold = \"5\"", "threshold must be a finite number"),
    ("window_seconds = 60|window_seconds = 1", "window_seconds"),
    ("cooldown_seconds = 300|cooldown_seconds = -1", "cooldown_seconds"),
    ('name = "payments-failed-spans"|name = "Bad Name"', "name must be"),
    ('service = "payments"|service = "payments"\nmetric = "x"', "metric is only used by metric signals"),
    ('service = "payments"|service = "payments"\ndenominator_metric = "x"', "denominator_metric is only used by metric_percentage"),
    ('service = "payments"|service = "payments"\nsearch = "x"', "only used by log_count"),
    ('group_by = ["service", "host.name"]|group_by = "service"', "group_by"),
    ('signal = "error_spans"|signal = "metric_avg"', "needs a metric name"),
    ('signal = "error_spans"|signal = "metric_percentage"\nmetric = "used"', "needs a denominator metric name"),
])
def test_invalid_rules_are_rejected_with_a_reason(change, message):
    old, new = change.split("|")
    with pytest.raises(alerts.RuleError, match=message):
        alerts.parse_rules(GOOD.replace(old, new))


def test_duplicate_names_are_rejected():
    with pytest.raises(alerts.RuleError, match="duplicate"):
        alerts.parse_rules(GOOD + GOOD)


def test_not_toml_is_rejected():
    with pytest.raises(alerts.RuleError, match="not valid TOML"):
        alerts.parse_rules("[[rule\nname=")


def rule(**over):
    base = dict(name="r", signal="error_spans", comparator=">", threshold=5, window_seconds=60, cooldown_seconds=300)
    return alerts.Rule(**{**base, **over})


class FakeStore:
    def __init__(self, value, samples=1, labels=None):
        self.measurements = [alerts.Measurement(labels or {}, value, samples)]

    def measure(self, rule):
        return self.measurements


class FakeState:
    def __init__(self):
        self.calls = []

    def apply(self, r, measurement, breached):
        self.calls.append((measurement, breached))
        return "fired" if breached else "ok"


def test_below_threshold_does_not_fire():
    state = FakeState()
    assert alerts.evaluate(rule(), FakeStore(5), state) == {"{}": "ok"}
    assert state.calls[0][1] is False


@pytest.mark.parametrize("comparator,value,fires", [
    (">", 6, True), (">", 5, False), (">=", 5, True),
    ("<", 4, True), ("<", 5, False), ("<=", 5, True),
])
def test_comparators(comparator, value, fires):
    state = FakeState()
    result = alerts.evaluate(rule(comparator=comparator), FakeStore(value), state)
    assert (result == {"{}": "fired"}) is fires


def test_metric_with_no_data_does_not_fire_even_for_less_than():
    state = FakeState()
    result = alerts.evaluate(rule(signal="metric_avg", metric="queue.depth", comparator="<", threshold=1),
                             FakeStore(0, samples=0), state)
    assert result == {"{}": "no_data"} and state.calls == []


def test_each_series_has_independent_state():
    store = FakeStore(9)
    store.measurements = [
        alerts.Measurement({"host.name": "a"}, 9, 1),
        alerts.Measurement({"host.name": "b"}, 1, 1),
    ]
    state = FakeState()
    results = alerts.evaluate(rule(group_by=("host.name",)), store, state)
    assert results == {'{"host.name":"a"}': "fired", '{"host.name":"b"}': "ok"}


def test_one_failing_rule_does_not_stop_the_others():
    class Flaky(FakeStore):
        def measure(self, r):
            if r.name == "broken":
                raise RuntimeError("storage timeout")
            return super().measure(r)

    class States:
        def for_rule(self, rule_id):
            return FakeState()

    results = alerts.run_once([("1", rule(name="broken")), ("2", rule(name="fine"))], Flaky(9), States())
    assert results == {"broken": {"": "error"}, "fine": {"{}": "fired"}}


def test_queries_bind_rule_values_and_group_names():
    class Client:
        def query(self, sql, parameters=None):
            self.call = (sql, parameters)
            return type("R", (), {"result_rows": [("host-a", 0.0, 0)]})()

    client = Client()
    hostile = "x' OR 1=1 --"
    alerts.Store(client).measure(rule(signal="log_count", search=hostile, service=hostile, group_by=(hostile,)))
    sql, parameters = client.call
    assert hostile not in sql
    assert parameters["search"] == hostile and parameters["group_0"] == hostile


def test_grouped_percentage_uses_subquery_labels():
    sql, parameters = alerts._query(rule(
        signal="metric_percentage", metric="disk.used", denominator_metric="disk.total", group_by=("host.name",)))
    assert sql.startswith("SELECT label_0,")
    assert parameters["metric"] == "disk.used" and parameters["denominator_metric"] == "disk.total"


def test_percentage_measurement():
    class Client:
        def query(self, sql, parameters=None):
            return type("R", (), {"result_rows": [(90.0, 2)]})()

    r = rule(signal="metric_percentage", metric="disk.used", denominator_metric="disk.total")
    assert alerts.Store(Client()).measure(r) == [alerts.Measurement({}, 90.0, 2)]


def test_histogram_quantile_interpolates_within_the_real_bucket():
    assert alerts._histogram_quantile([10.0, 20.0], [0, 10, 0], 0.95) == 19.5
    assert alerts._histogram_quantile([10.0, 20.0], [10, 0, 10], 0.5) == 10.0
    assert alerts._histogram_quantile([10.0, 20.0], [0, 0, 10], 0.99) == 20.0


def test_histogram_quantile_aggregates_only_matching_bounds():
    class Client:
        def query(self, sql, parameters=None):
            return type("R", (), {"result_rows": [
                ([10.0], [0, 10], 10), ([10.0], [10, 0], 10),
            ]})()

    measurement = alerts.Store(Client()).measure(rule(signal="histogram_quantile", metric="latency", quantile=0.5))[0]
    assert measurement.value == 10.0 and measurement.samples == 20


def test_percentage_description_includes_percent_signs():
    r = rule(signal="metric_percentage", metric="disk.used", denominator_metric="disk.total", comparator=">", threshold=80)
    assert alerts.describe(r, 90) == "r: percentage of disk.used in disk.total is 90%, which is > 80% over 60s"
