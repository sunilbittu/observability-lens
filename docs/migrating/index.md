# Migrating to Tracemelt

!!! warning "Status: prototype"
    These guides cover the telemetry path only: pointing existing OTLP or
    collector pipelines at Tracemelt. Dashboards, saved queries and alert rules
    do not convert automatically. Rebuild alert rules with the
    [rules guide](../alerting/rules.md).

Tracemelt ingests OTLP over HTTP (`4318`) and gRPC (`4317`) with a bearer token
from a service account. Anything that can export OTLP can migrate by changing an
endpoint and a header. Run the old and new backends in parallel until you trust
the data.

## Common steps

1. Create a team and a service account in Tracemelt. Copy the token once.
2. Add a second exporter that sends to Tracemelt. Keep the old exporter.
3. Compare counts and error rates for a few days.
4. Rebuild the alerts you rely on, then remove the old exporter.

Collector exporter block:

```yaml
exporters:
  otlphttp/tracemelt:
    endpoint: https://tracemelt.example.com:4318
    headers:
      Authorization: "Bearer ${env:TRACEMELT_TOKEN}"
```

Add `otlphttp/tracemelt` to the `exporters` list of each pipeline.

Tracemelt overwrites `service.name` and the tenant from the service account, so
do not rely on client-supplied values for either.

## From Grafana (Tempo, Loki, Mimir, Prometheus)

- Tempo, Loki and Mimir all accept data from an OpenTelemetry Collector. Add the
  exporter above beside your `otlp`, `loki` and `prometheusremotewrite` exporters.
- Prometheus scrape targets: run a collector with the `prometheus` receiver and
  export to Tracemelt as OTLP metrics. Tracemelt stores gauges, sums and
  histograms.
- Grafana dashboards and LogQL/PromQL/TraceQL queries do not carry over.

## From SigNoz

SigNoz already stores OTLP in ClickHouse and uses collector pipelines, so the
exporter above is a one-line change. Historical data stays in SigNoz: Tracemelt
does not import another system's ClickHouse tables.

## From Datadog

- Replace the Datadog Agent or tracer with the OpenTelemetry SDK or the
  Datadog exporter in a collector, then add the exporter above.
- Datadog-specific tags map to OTLP attributes. Names that contain Datadog
  conventions (`env`, `version`) become ordinary attributes.
- APM, RUM and monitor definitions do not convert.

## From Elasticsearch / ELK

- Logs: replace Filebeat with a collector using the `filelog` receiver, then add
  the exporter above.
- Tracemelt does not ingest Elasticsearch indices. Keep Elasticsearch for
  historical search until retention on it expires.
- Kibana dashboards and KQL do not carry over.

## Related

- [Ingest security](../operations/ingest-security.md)
- [Retention cost model](../operations/retention-cost-model.md)
