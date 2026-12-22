# Testing and verification

The [Checks workflow](../.github/workflows/checks.yml) defines the CI jobs and runtime versions. JavaScript unit and build jobs use Node 20. The collector and SDK fixtures use Python 3.13, while the detector pipeline uses Python 3.11 with its pinned requirements.

## Unit tests and builds

From the repository root, install Python requirements into a virtual environment with the intended runtime. Keep the SDK and detector environments separate when running the CI versions.

```bash
python -m pip install -r data-collector/requirements.txt
python -m unittest discover -s data-collector
python -m unittest discover -s redis-gears -p test_script.py
python -m pip install -r client-sdks/python/test_requirements.txt
python client-sdks/python/run_tests.py --unit
```

```bash
python -m pip install -r ai-service/requirements.txt
python -m unittest discover -s aggregator -p test_aggregator.py
python -m unittest discover -s ai-service -p test_detector.py
python -m unittest discover -s real-data-collector -p test_prometheus_pilot.py
node --test service-a/traffic.test.js
```

```bash
npm ci --prefix dashboard-bff
npm test --prefix dashboard-bff
npm ci --prefix dashboard-ui
CI=true npm test --prefix dashboard-ui -- --runInBand
npm run build --prefix dashboard-ui
npm ci --prefix client-sdks/javascript
(cd client-sdks/javascript && node run_tests.js --unit)
```

The BFF suite starts its own Redis process and needs `redis-server` and permission to use loopback sockets. Check the [SDK guide](../client-sdks/README.md) for opt-in integration and real Express and Flask example tests.

```bash
CHECK_QUERIES=1 python -m unittest discover -s deploy-check   # Without the variable, the tests that need Docker are skipped.
```

## Compose and browser checks

Validate the service definitions without starting containers.

```bash
docker compose config --quiet
docker compose --profile gears-demo config --quiet
docker compose --profile sdk config --quiet
docker compose -f deployments/docker-compose.production.yml config --quiet
docker compose -f deployments/docker-compose.production.yml -f deployments/docker-compose.prometheus.yml config --quiet
```

Use an isolated project and fresh Redis storage for the [hosted smoke test](../tests/compose-smoke.mjs). It exercises real forwarding, warm-up, incident detection, matching alert IDs over HTTP and WebSocket, missed-alert replay after a BFF restart, and counting again after Redis loses its data. The [workflow](../.github/workflows/checks.yml) shows the exact override and environment of the hosted job.

For an HTTPS browser check, use the [disposable deployment](../deployments/README.md#disposable-qualification). Open the authenticated dashboard using a trusted certificate. Verify the same origin is used for HTTP and WSS. Check the status banner, incident list, and traffic table with the keyboard at desktop and narrow widths. Stop the BFF during an incident and confirm the banner says it may be out of date. Restart only the BFF after writing an alert during the outage and verify a cursor request restores exactly one row. Dismiss it, reload, and confirm the retained row is available again.

For repeatable workload and Redis promotion measurements, follow the [qualification runbook](../deployments/README.md#disposable-qualification). Record the candidate commit, dependency versions, fixture volume, measured outcomes, and scope of the environment with the results.
