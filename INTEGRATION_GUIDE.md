# Integrating an application

The enhanced collector accepts application measurements, business measurements, and log events. Choose a local SDK profile for development or the authenticated HTTPS deployment for a controlled host. The default relay on port 4000 serves demo traffic.

## Start a local collector

From the repository root, start the SDK profile. To exercise authentication, set `ANOMALY_API_KEY` to a test-only token in the shell before starting the service.

```bash
docker compose --profile sdk up -d --build sdk-collector
export ANOMALY_COLLECTOR_URL=http://127.0.0.1:5001
curl -fsS "$ANOMALY_COLLECTOR_URL/health"
```

This profile shares Redis with the local demo. Use synthetic inputs while running it together with the generator. On the HTTPS deployment, use the ingress URL with a trusted certificate and the separately provisioned SDK bearer token.

## Send application metrics

Use stable, low-cardinality route templates and service labels. Prefix route templates with the method, such as `POST:/api/orders`, to match the recognized fingerprint labels. Avoid identifiers in paths and do not put personal data in numeric custom fields. Report the completed HTTP status and duration in milliseconds. For request handlers, use the background SDK instrumentation so a slow or unavailable collector does not hold up the application response.

With no authentication configured in the local profile, run this example. If authentication is configured, add the header `-H "Authorization: Bearer $ANOMALY_API_KEY"`.

```bash
curl -fsS "$ANOMALY_COLLECTOR_URL/api/metrics" \
  -H 'Content-Type: application/json' \
  -d '{"service":"checkout","endpoint":"POST:/api/orders","metrics":{"status_code":201,"response_time":87,"payload_size":256}}'
```

The [SDK guide](client-sdks/README.md) has runnable Express and Flask examples and their integration tests. The [API reference](docs/API.md#enhanced-collector) lists schemas, bounds, statuses, and retry semantics.

## Send a business observation or log event

The collector can generate a rule alert for a business value outside an explicit inclusive range, or for an error-level log event. Send trusted, bounded labels and generic messages. Producer-supplied raw log content and business metadata are discarded by the collector. The example values are synthetic.

```bash
curl -fsS "$ANOMALY_COLLECTOR_URL/api/business-metrics" \
  -H 'Content-Type: application/json' \
  -d '{"service":"checkout","metric_name":"order_failure_count","value":12,"expected_range":[0,5]}'

curl -fsS "$ANOMALY_COLLECTOR_URL/api/logs" \
  -H 'Content-Type: application/json' \
  -d '{"service":"checkout","log_level":"ERROR","message":"Synthetic checkout failure"}'
```

If the full demo stack is also running, check these rule alerts through `http://127.0.0.1:8080/api/anomalies`. On HTTPS, use the dashboard’s Basic credentials for reads and the SDK bearer key for ingestion. The hostname and port are those of the ingress.

## Verify delivery and choose a retry policy

- Start with a health check followed by a synthetic metric write. The opt-in SDK tests perform both against the actual configured collector.
- Use batches of up to 100 validated records within the 256 KiB body limit. Include an idempotency key for a logical write that may be retried. Reuse the key with identical content. Handle 409 as a key conflict.
- Treat backpressure and missing collector responses as normal failure modes. JavaScript retries selected transient errors. Python direct sends are synchronous; Python middleware queues telemetry and can drop records when full.
- Express middleware derives the numeric `payload_size` from the final response’s `Content-Length` in bytes. Missing or unusable lengths become zero. The framework example tests this against real Express responses.
- Fixed endpoint and status buckets drive version 1 detection. Ingested latency, arbitrary route labels, and business values do not automatically add model features. Use the [architecture guide](docs/ARCHITECTURE.md#fingerprints-and-detection) to choose test inputs and interpret alerts.

See the [HTTPS deployment guide](deployments/README.md) for auth, rate limits, certificates, and the Prometheus pilot.
