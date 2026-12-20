# Architecture

The demo generator calls the Flask relay, which forwards requests to the demo application and records the observed status, endpoint, and duration bucket. Ingested SDK application metrics update the same request sketches. A separate Prometheus mode derives windows from a selected upstream HTTP counter. Each mode feeds the same versioned detector interface.

```mermaid
flowchart LR
    Generator --> Relay --> Application
    Relay --> Sketches
    SDK --> Collector --> Sketches
    Sketches --> Aggregator --> Windows
    Prometheus --> Pilot --> Windows
    Windows --> Detector --> Alerts
    Collector --> Alerts
    Alerts --> BFF --> Dashboard
    Windows --> BFF
    Sketches --> BFF
```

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
| `anomaly-detector:v1` | Default detector checkpoint, including training vectors and last processed window. The pilot appends `:prometheus-system-fingerprints`. |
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

Shares use the measured outcome count as their denominator. Unlisted endpoints and outcomes can contribute to volume. Empty observations, resets, unavailable dependencies, and invalid windows do not produce synthetic samples.

The detector validates the vector, window bounds, and rate. It trains on observed windows with zero measured failures. `TRAINING_TARGET` is clamped to 4–600. Demo Compose defaults to 4 and single-host Compose to 8. After warm-up, the seeded Isolation Forest scores windows against the retained baseline. An explicit rule also triggers when the observed share of `500`, `502`, `503`, and `599` outcomes reaches 50%. Model deviations use `kind: model` and the explicit rule uses `kind: rule`. Keep one writer per checkpoint. Latency and custom numeric fields are available for inspection outside version 1 scoring.

Readiness of the transport is independent of detector progress. The BFF reports `unavailable` for absent or invalid status, `idle` before a valid window, `warming_up` during training, `active` after training, and `stale` when the last observed window is older than the greater of 30 seconds or three window durations.

## Alert delivery and retention

The Redis stream ID is the shared identifier across HTTP, WebSocket, and replay. On reconnect the dashboard requests events after its synchronized cursor, combines responses with live events, deduplicates, and shows newest first. It holds at most 100 and can display 10, 25, 50, or 100. Dismissal applies within the current visit. Reloading can show retained alerts again. Recovery is bounded by stream retention.

The demo binds only local ports and keeps Redis unpublished with append-only storage. The single-host deployment uses separate bearer and Basic authentication at its HTTPS ingress. For route contracts and recovery procedures, see the [API reference](API.md) and [deployment guide](../deployments/README.md).
