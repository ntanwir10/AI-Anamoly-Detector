# AI Anomaly Detector Client SDKs

The Python SDK is in `python/anomaly_client.py`. It provides a synchronous HTTP client, request tracking, timers, and a decorator. The JavaScript SDK is in `javascript/anomaly-client.js`. It provides a Promise-based HTTP client and Express and Koa middleware.

Use the [integration guide](../INTEGRATION_GUIDE.md) to choose an origin and the [API reference](../docs/API.md#enhanced-collector) for record fields, response codes, and retention. The default demo relay has no SDK ingestion routes.

JavaScript middleware records one metric at response completion and allows up to 32 outstanding sends per client. Python middleware uses one background sender per middleware instance with up to 32 waiting records. Both drop new telemetry when their buffer is full. Pending telemetry can be lost during shutdown. Direct sends preserve their existing synchronous or explicitly awaited semantics.

The JavaScript client defaults to three total attempts for eligible transport failures and HTTP 408, 429, 500, 502, 503, and 504. It sends the same generated idempotency key on each retry of a logical POST. The collector retains keyed responses for 24 hours. An identical retry returns the original response and a changed request using the key returns HTTP 409. Python has no automatic retry or idempotency policy. Clients can supply their own `Idempotency-Key` with direct HTTP requests.

Use route templates and numeric measurements. Express middleware converts the completed response’s `Content-Length` to a numeric `payload_size` in bytes, using zero if the header is missing or unusable. When using the generic Koa middleware, account for its use of `ctx.path` when paths can contain identifiers.

The ingestion API accepts application metrics, business metrics, and logs individually or in batches of 1 to 100 records. The total JSON body is limited to 256 KiB. The collector validates every record before a batch write and returns HTTP 400 for an invalid batch. It stores numeric measurements, normalized labels, and bounded metadata for log severity and rule results. Raw log bodies, log context, business metadata, and endpoint query strings are discarded.

## Unit tests

Use Python 3.13 and Node 20 for the CI test environments. Unit tests use mocked HTTP and run by default.

```bash
cd client-sdks/python
python -m pip install -r test_requirements.txt
python run_tests.py --unit
```

```bash
cd client-sdks/javascript
npm ci
node run_tests.js --unit
```

Both runners accept `--coverage` to measure unit coverage locally.

## Express and Flask examples

From a clean checkout, use Node 20 and Python 3.13. Run these commands from the repository root.

```bash
npm ci --omit=dev --prefix client-sdks/javascript
npm ci --prefix client-sdks/integration_examples
python3.13 -m venv client-sdks/integration_examples/.venv
client-sdks/integration_examples/.venv/bin/python -m pip install -r client-sdks/integration_examples/requirements.txt
```

When the enhanced collector is running, start the apps in separate terminals. In each terminal, export `ANOMALY_API_KEY` with the collector's bearer token if authentication is enabled. The apps also accept the older `ANOMALY_DETECTOR_URL` variable. Without a collector URL, request telemetry is disabled.

```bash
ANOMALY_COLLECTOR_URL=http://127.0.0.1:5001 node client-sdks/integration_examples/javascript_express_example.js
```

```bash
ANOMALY_COLLECTOR_URL=http://127.0.0.1:5001 client-sdks/integration_examples/.venv/bin/python client-sdks/integration_examples/python_flask_example.py
```

Both servers bind to loopback. Set `PORT` to override the Express default of `3500` or the Flask default of `5000`. Each app serves `/health` and `/api/timed-operation`. Health reflects the app's status and whether telemetry is configured. Add `?outcome=slow` to simulate 250 ms of app work or `?outcome=fail` to return a synthetic HTTP 500.

```bash
curl -i 'http://127.0.0.1:3500/api/timed-operation?outcome=slow'
curl -i 'http://127.0.0.1:5000/api/timed-operation?outcome=fail'
```

To see connection failures locally, leave the configured collector stopped and repeat the requests. The apps still return HTTP 200 and 500 respectively, and the SDK logs the failed sends.

Telemetry includes route templates, elapsed time and response status. These examples omit caller IDs, raw paths, query strings, bodies and request headers. Use stable route labels and keep identifying data out of direct metric and log payloads too. The SDK sends example metrics in the background with a five-second collector timeout. A failed send leaves the app response intact. Direct SDK methods for logs, business metrics, batch writes and collector health are available for separately scheduled work.

Run the framework integration check after installing both examples.

```bash
client-sdks/integration_examples/.venv/bin/python client-sdks/integration_examples/check_examples.py
```

The check starts real Express and Flask servers and a synthetic collector on ephemeral loopback ports. It holds a collector response open, verifies app responses and payloads, checks one metric per tracked request, then shuts down the collector and checks that each app still serves traffic. It needs neither Docker nor real credentials.

## Opt-in integration tests

From the repository root, start the opt-in enhanced collector. Set `ANOMALY_API_KEY` before starting it if you want to require a bearer token.

```bash
docker compose --profile sdk up -d --build sdk-collector
export ANOMALY_COLLECTOR_URL=http://127.0.0.1:5001
```

Use the same `ANOMALY_API_KEY` for both tests if you configured one. The profile binds to loopback and shares the local Compose Redis instance. Use synthetic test data. The default collector on port 4000 serves demo forwarding.

Run `python run_tests.py --integration` from `client-sdks/python` and `node run_tests.js --integration` from `client-sdks/javascript`. Each suite checks collector health and writes a synthetic application metric. The runners also accept `--all` to include unit and integration tests in one run. A missing target, unhealthy collector, failed write, or unexpected status fails the selected integration suite.

For an isolated HTTPS check, point `ANOMALY_COLLECTOR_URL` at the ingress, use a certificate trusted by both runtimes, and set `ANOMALY_API_KEY` to the SDK bearer token. The dashboard username and password are separate. See the [deployment guide](../deployments/README.md).
