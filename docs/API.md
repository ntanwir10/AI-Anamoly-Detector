# API reference

## Service origins

| Service | Local Compose origin | HTTPS deployment |
| --- | --- | --- |
| Demo relay | `http://127.0.0.1:4000` | Local demo only |
| Enhanced collector | `http://127.0.0.1:5001` with the `sdk` profile | Shared HTTPS origin. Bearer auth for writes, config, and scrape. |
| Dashboard BFF | `http://127.0.0.1:8080` | Shared HTTPS origin. Basic auth for dashboard reads and WebSocket. |
| Dashboard UI | `http://127.0.0.1:3001` | Shared HTTPS origin with Basic auth |

The gateway’s public `/health` probes the enhanced collector. The deployment also probes BFF `/health` separately on the private network. Use the [deployment guide](../deployments/README.md) for setting up HTTPS.

## Enhanced collector

POST requests accept a JSON object with media type `application/json` or `application/*+json`. JSON bodies have a 256 KiB limit. Duplicate keys and non-finite numeric values are rejected. Input timestamps are ISO 8601, normalized to UTC. An omitted timestamp uses the collector clock and a timestamp without an offset is interpreted as UTC. Successful responses include `status` and an epoch-seconds `timestamp`.

| Route | Required fields | Optional fields and effects |
| --- | --- | --- |
| `POST /api/metrics` | `service` (up to 128 chars), `endpoint` (up to 512 chars), `metrics` (object, up to 32 keys) | `timestamp`, `source_service` (up to 128 chars). In `metrics`, integer `status_code` ranges from 100 to 599 with default 200. Numeric `response_time` in milliseconds and `payload_size` in bytes are nonnegative and default to 0. |
| `POST /api/business-metrics` | `metric_name` (up to 128 chars), finite numeric `value` | `timestamp`, `service`, `metadata` object, and `expected_range` as an empty array or an ordered inclusive pair. A value outside the pair creates a rule alert. Response includes `anomaly_detected`. |
| `POST /api/logs` | `service` (up to 128 chars), `log_level` | `timestamp`, `message` (up to 8,192 chars), and `context` object. Levels normalize to uppercase. `ERROR`, `FATAL`, `CRITICAL`, `ALERT`, and `EMERGENCY` create a generic rule alert. Also accepts `TRACE`, `DEBUG`, `INFO`, `NOTICE`, `WARN`, and `WARNING`. |
| `POST /api/batch` | `metrics` array with 1–100 records | Each record uses the corresponding single-route schema and has `type` of `application` (default), `business`, or `log`. Success includes `processed` and `errors: []`. |
| `GET /health` | None | Unauthenticated Redis and required-sketch readiness. |
| `GET /config` | Bearer token when enabled | Collector configuration and features. |
| `GET /metrics` | Bearer token when enabled | Prometheus text exposition for collector counters and gauges. |

Successful single writes also include a `message`. The collector strips endpoint query strings and fragments and retains numeric application measurements with printable names of 1–64 characters. Stable route templates are still required for identifiers embedded in a path. Latency buckets are under 100 ms, 100 to under 500 ms, and 500 ms or higher. Business metadata, log bodies, and log context are discarded. Alert summaries contain bounded labels and omit raw business values and log contents.

A configured key requires `Authorization: Bearer <key>`. `API_KEY_FILE` takes precedence over `API_KEY`, and `REQUIRE_API_KEY=1` requires a key at startup. The local SDK profile maps `ANOMALY_API_KEY` to the collector. Collectors return 400 for invalid schema, malformed JSON, or invalid key format, 401 for failed authentication, 409 for an idempotency conflict, 413 for an oversized body, 415 for a wrong media type, and 503 for unavailable Redis operations. The HTTPS ingress returns 413 and 429 for its own size and rate limits. Those two responses can have an ingress-generated body.

### Batch and idempotency

All records are validated before the collector writes any of them. `Idempotency-Key` is optional and accepts 1–128 visible ASCII characters without whitespace. It is shared across ingestion routes. A retry with the same route and canonical parsed payload returns the saved successful response for 24 hours while the key is retained. Valid changed content with the same key returns 409.

Redis serializes keyed requests and the collector preflights the required keys. An unexpected Redis command error can leave partial effects. A digest-only failure marker causes an identical keyed retry to return 503 until expiry, to avoid writing the batch again. Use keyed retries for one logical submission and record durable delivery separately if your application needs it.

## Dashboard BFF

| Route | Result |
| --- | --- |
| `GET /health` | Readiness for both Redis history access and the live stream reader. Returns 503 when either is unavailable. The compatibility field `alert_subscription` refers to Redis Streams reader readiness. |
| `GET /api/anomalies` | Up to 100 retained alerts, newest first, with `Cache-Control: no-store`. An optional `after` Redis stream ID is exclusive. Invalid cursors return 400 and history failures return 503. |
| `GET /api/fingerprints` | Up to 100 recent records with `streamId`, `timestamp`, `timestampRaw` and parsed `fingerprint`. Malformed stored JSON is skipped. Read failures return 500. |
| `GET /redis-data` | Sketch counts for fixed endpoint labels and every observed HTTP status, optional demo topology, detector state, and up to 10 recent fingerprints with raw JSON in `data`. The Prometheus overlay includes `sourceHealth`. Metric read failures return 503 with detector state when readable. |
| `GET /ws` with WebSocket upgrade | Live JSON with the history fields and a compatibility `ts` alias. Unhealthy reader closes sockets with code 1013. Sends `{"type":"heartbeat"}` every 5 seconds, which is not an alert. Reconnect if nothing arrives for 15 seconds. The HTTPS ingress requires an exact same-origin HTTPS `Origin`. |

An alert has `id` (Redis stream ID), `timestamp` (UTC ISO string derived from the ID), `message`, and `severity`. It can also carry `source`, `kind` (`rule` or `model`), `service`, and `fingerprint_id`. Use HTTP history for cursor-based catch-up and deduplicate by `id` when combining it with WebSocket events. Catch-up is limited to the retained stream. Nginx closes a WebSocket after five minutes without upstream data, which triggers the dashboard’s reconnect and catch-up.

The dashboard uses the page’s origin for HTTPS and the page’s hostname with port 8080 for local HTTP. A dashboard image built with `REACT_APP_BFF_URL` can override the common HTTP and WebSocket backend. The local BFF has permissive CORS and no application-level auth. Keep it behind the configured ingress for shared deployments.

## Demo relay

`/forward/service-b/<path>` accepts GET, POST, PUT, DELETE, and PATCH, preserves query strings and request bodies, and forwards through the configured demo upstream. It strips hop-by-hop headers and does not follow upstream redirects. `GET /health` checks Redis sketches and `GET /metrics` returns JSON counters. The relay has no SDK ingestion routes.
