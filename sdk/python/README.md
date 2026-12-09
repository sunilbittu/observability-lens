# tracemelt for Python

**Status: prototype.** Published to PyPI as `tracemelt` (0.1.0).

```bash
pip install tracemelt
```

A thin wrapper over the OpenTelemetry Python SDK. It sends traces, metrics, logs
and events to a tracemelt collector over OTLP/HTTP.

```bash
TRACEMELT_SERVICE_NAME=api \
TRACEMELT_ENDPOINT=https://127.0.0.1:4318 \
TRACEMELT_INGEST_TOKEN="$(scripts/service-token.sh storefront)" \
REQUESTS_CA_BUNDLE="$PWD/.secrets/tls/ca.crt" \
tracemelt app.py
```

```python
import tracemelt

tracemelt.count("orders")
tracemelt.gauge("queue.depth", 7)
tracemelt.timing("checkout.latency", 12.5)
tracemelt.event("order.placed", {"product": "kettle", "quantity": 2, "value_cents": 2598})
```

Full reference, failure behaviour and limits: `docs/instrumentation/sdks.md`.

Run the tests with `pip install -e ".[dev]" && pytest`.
