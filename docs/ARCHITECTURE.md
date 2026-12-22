# Architecture

The demo generator calls the Flask relay, which forwards requests to the demo application and records the observed status and endpoint. Only the SDK collector records duration buckets. Ingested SDK application metrics update the same request sketches. A separate Prometheus mode derives windows from a selected upstream HTTP counter. Each mode feeds the same versioned detector interface.

### Default stack

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/architecture-system-dark.svg">
  <img alt="Default stack: service-a calls service-b through data-collector, which counts requests in Redis sketches. The aggregator turns counts into windows, ai-service reads them and writes alerts, and dashboard-bff sends alerts and metrics to the dashboard." src="images/architecture-system-light.svg">
</picture>

Arrows follow the data. Every sketch, stream, and key is in one Redis container.

### Input modes

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/architecture-inputs-dark.svg">
  <img alt="Three inputs. The SDK collector and the demo relay count into Redis sketches, which the aggregator turns into windows. The Prometheus pilot writes windows directly. ai-service reads the windows and writes alerts. The SDK collector can also write rule alerts." src="images/architecture-inputs-light.svg">
</picture>

The Prometheus overlay replaces the aggregator with the pilot, which writes `prometheus-system-fingerprints` instead of `system-fingerprints`.

### Live demo on Vercel

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/architecture-vercel-dark.svg">
  <img alt="Vercel layout: one Daemon runs service-a, service-b, data-collector, aggregator, and ai-service and stores its data in Redis Cloud. dashboard-bff reads Redis and serves the browser, which loads dashboard-ui as static files." src="images/architecture-vercel-light.svg">
</picture>

Every part of the pipeline runs in one Daemon, which cannot receive traffic. See the [Vercel guide](../deployments/vercel/README.md).

The diagrams are drawn from `docs/images/architecture-*.json`. The first two list the source lines behind each box.

The Python aggregator owns the SDK-backed stream. The Prometheus overlay selects the pilot’s own stream and checkpoint. Collector rules can send alerts independently of model warm-up. The BFF serves retained alerts over HTTP and tails the same Redis stream for live WebSockets.

## Redis data model

| Redis key | Purpose |
| --- | --- |
| `endpoint-frequency`, `status-codes`, `response-times` | Count-Min Sketches of method and route, HTTP outcomes, and latency buckets. Counts are estimates. |
| `service-calls` | Cuckoo filter for seen service pairs. The dashboard tests membership for the demo pair. |
| `business-metrics` | Count-Min Sketch of business metric submissions. Numeric observations are in the detail stream. |
| `detailed-metrics`, `business-metrics-stream`, `log-metrics-stream` | Enhanced collector telemetry, at most 10,000 entries per stream. |
| `system-fingerprints`, `prometheus-system-fingerprints` | Measured windows, at most 600 per stream. |
| `anomaly-alerts` | Retained model and rule alerts, at most 100 entries. |
| `anomaly-detector:v1` | Default detector checkpoint, including training vectors, usual error shares, and last processed window. The pilot appends `:prometheus-system-fingerprints`. |
| `anomaly-detector:v1:status` and the pilot equivalent | Detector heartbeat and progress with a 30-second TTL. |
| `prometheus-source-health` | Expiring provider status for the Prometheus pilot. |
| `gears-demo-fingerprints` | Optional Gears output, isolated from the detector. |

The relay records upstream transport failures as status 599 in Redis while returning 502 to the caller. It keeps sketch writes separate from optional service topology updates. Its upstream is configured by the operator.

## Fingerprints and detection

A version 1 fingerprint stores `schema_version`, `window_start_ms`, `window_end_ms`, `sample_count`, and `data`. The window bounds are Unix milliseconds and `data` is a JSON array of 20 finite numbers in this order.

| Features | Order |
| --- | --- |
| Endpoint shares | `GET:/api/data`, `GET:/api/error`, `GET:/api/users`, `POST:/api/users`, `GET:/api/orders`, `GET:/api/admin`, `GET:/api/gateway` |
| Status shares | `200`, `201`, `400`, `401`, `403`, `404`, `409`, `429`, `500`, `502`, `503`, `599` |
| Request rate | Observed sample count divided by window duration in seconds |

Shares use the measured outcome count as their denominator. Other 4xx codes count toward `400` and other 5xx codes toward `500`, so a `422` or `504` is never invisible. Unlisted endpoints and other outcomes contribute only to volume. Empty observations, resets, unavailable dependencies, and invalid windows do not produce synthetic samples.

The detector validates the vector, window bounds, and rate, then checks each window in this order.

| Check | Alerts when | `kind` |
| --- | --- | --- |
| Outage | At least half of requests fail with a 5xx or transport error, adding up to at least 5 over consecutive windows. Active from the first window, including during warm-up | `rule` |
| Server errors | Their share is well above normal, two windows in a row | `rule` |
| Client errors | Their 4xx share is well above normal, two windows in a row. Needs a finished warm-up | `rule` |
| Traffic pattern | The seeded Isolation Forest finds the window unlike recent traffic, two windows in a row. Needs a finished warm-up | `model` |

"Well above normal" means at least 5 such errors, and a share above the usual one by the largest of 4 standard errors, 4 times its usual variation between windows, or 2 percentage points. During warm-up, the detector assumes that up to 10% server errors can be normal.

`TRAINING_TARGET` sets the number of warm-up windows, clamped to 4–600. Demo Compose defaults to 4 and single-host Compose to 60, which is 5 minutes. Windows with unusual server errors are never learned from. The usual server error share is learned once, during warm-up, so a service that fails slowly does not become the new normal. The usual client error share and the traffic model are updated after every `TRAINING_TARGET` accepted windows, so they follow daily and permanent changes. A new pattern must last that long before it counts as normal. Until then it keeps alerting, about 5 minutes with the single-host default.

Known limits:

- A traffic surge alone does not alert. Neither does a change of route or volume if the service only ever used one route during training.
- Server errors already present during warm-up are learned as normal. A lasting rise in server errors keeps alerting. In both cases, [learn the baseline again](../deployments/README.md#learn-the-baseline-again) once the new level is accepted.
- Quiet services see partial failures late. With 5 requests per window, a 20% failure was caught within 10 minutes in 72% of simulated runs, against 100% within a minute at 30 requests per window. Aim for at least 20 requests per window by raising `INTERVAL_SECONDS`. Outages are not affected.

Keep one writer per checkpoint. Latency and custom numeric fields are available for inspection outside version 1 scoring.

Readiness of the transport is independent of detector progress. The BFF reports `unavailable` for absent or invalid status, `idle` before a valid window, `warming_up` during training, `active` after training, and `stale` when the last observed window is older than the greater of 30 seconds or three window durations.

## Alert delivery and retention

The Redis stream ID is the shared identifier across HTTP, WebSocket, and replay. On reconnect the dashboard requests events after its synchronized cursor, combines responses with live events, deduplicates, and shows newest first. It holds at most 100 alerts. Repeats of the same alert within a minute, or four windows if longer, are shown as one incident. A traffic incident counts as active until four windows pass without its alert, judged by the server's times. Alerts from logs or business metrics count as active for one minute. Only ended incidents can be dismissed, for the current visit. Reloading can show retained alerts again. Recovery is bounded by stream retention.

The demo binds only local ports and keeps Redis unpublished with append-only storage. The single-host deployment uses separate bearer and Basic authentication at its HTTPS ingress. For route contracts and recovery procedures, see the [API reference](API.md) and [deployment guide](../deployments/README.md).
