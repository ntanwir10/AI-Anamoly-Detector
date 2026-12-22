# AI-Driven Distributed System Anomaly Detection

A Redis-backed anomaly detection demo for HTTP services. RedisBloom sketches summarize request traffic, Redis Streams retain fingerprints and alerts, and a Python detector evaluates measured windows with an Isolation Forest and explicit error-rate rules. A React dashboard shows detector state, traffic, and retained and live alerts.

Built for the **Beyond the Cache** prompt. [Redis AI Challenge](https://dev.to/challenges/redis-2025-07-23)

## Live demo

**[anomaly-detector-sigma.vercel.app](https://anomaly-detector-sigma.vercel.app)**

The traffic is simulated: nine minutes of normal requests, then one minute of failures. The detector is the real one. On the free plan the pipeline stops when its monthly quota runs out, and the dashboard then reports that the detector is not running or has no recent traffic.

![Dashboard during an outage: a red banner says at least half of requests are failing, above the incident list and traffic charts](docs/images/dashboard-outage.png)

<details>
<summary>The same dashboard in normal operation</summary>

![Dashboard in normal operation: the banner says no problems detected](docs/images/dashboard-normal.png)

</details>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-system-dark.svg">
  <img alt="Default stack: service-a calls service-b through data-collector, which counts requests in Redis sketches. The aggregator turns counts into windows, ai-service reads them and writes alerts, and dashboard-bff sends alerts and metrics to the dashboard." src="docs/images/architecture-system-light.svg">
</picture>

[Architecture and Redis data model](docs/ARCHITECTURE.md) covers the SDK and Prometheus inputs.

## Choose a mode

| Mode | Use it to | Entry point |
| --- | --- | --- |
| Local demo | Watch seeded traffic warm the detector, then switch to a reproducible failure scenario | [Quick start](#quick-start) |
| Local SDK profile | Try application, business, and log ingestion with synthetic data | [Integration guide](INTEGRATION_GUIDE.md) |
| Single-host HTTPS | Run SDK ingestion and the dashboard behind authenticated TLS ingress with private Redis | [Deployment guide](deployments/README.md) |
| Vercel demo | Host the whole demo on Vercel with Redis Cloud | [Vercel guide](deployments/vercel/README.md) |
| Deployment check | Pass or fail a deploy on whether errors went up. One command, no Redis or dashboard | [Deployment check](deploy-check/README.md) |
| Prometheus pilot | Feed observed HTTP counter deltas to a separate detector checkpoint | [Prometheus overlay](deployments/README.md#prometheus-pilot) |
| RedisGears showcase | Run a separate, one-shot fingerprint example | [Optional Gears demo](#optional-gears-demo) |

## Quick start

Install Docker with the Compose plugin. The demo Redis module image is pinned to Linux amd64. ARM hosts need working amd64 emulation.

```bash
docker compose up -d --build --wait --wait-timeout 120
```

Open [the dashboard](http://127.0.0.1:3001) and wait for the detector to report active. By default, the generator sends one request per second and the detector needs four valid clean windows, usually about 20 seconds of observation after startup. For a repeatable zero-alert baseline, use a fresh disposable project and volume. Reused storage can contain earlier alerts and training state.

| Service | Local URL |
| --- | --- |
| Dashboard | [http://127.0.0.1:3001](http://127.0.0.1:3001) |
| Demo application | [http://127.0.0.1:3000/api/data](http://127.0.0.1:3000/api/data) |
| Demo relay readiness | [http://127.0.0.1:4000/health](http://127.0.0.1:4000/health) |
| Dashboard BFF readiness | [http://127.0.0.1:8080/health](http://127.0.0.1:8080/health) |

Switch only the traffic generator to the incident fixture, then return it to baseline. Watch the dashboard and query HTTP history to see the same retained ID.

```bash
DEMO_MODE=incident docker compose up -d --no-deps service-a
curl -sS http://127.0.0.1:8080/api/anomalies
DEMO_MODE=baseline docker compose up -d --no-deps service-a
```

Allow the incident to run for at least one full aggregation window before querying. The incident sends failing requests to `/api/error`. The detector can report an alert when the observed window reaches the failure threshold. `DEMO_MODE=mixed` uses `DEMO_SEED` and `ERROR_PROB` to generate repeatable mixed traffic. See [.env.example](.env.example) for defaults.

Use these checks if startup stalls or the dashboard remains idle.

```bash
docker compose ps
docker compose logs --tail 60 data-collector aggregator ai-service dashboard-bff
docker compose exec -T redis-stack redis-cli XREVRANGE system-fingerprints + - COUNT 3
docker compose exec -T redis-stack redis-cli XREVRANGE anomaly-alerts + - COUNT 3
```

The demo ports bind to loopback and Redis is reachable through Compose only. `docker compose down` stops the stack and retains its named Redis volume. Identify any existing Redis mount before upgrading an older checkout.

### Optional Gears demo

```bash
docker compose --profile gears-demo run --build --rm redis-gears
docker compose exec -T redis-stack redis-cli XREVRANGE gears-demo-fingerprints + - COUNT 1
```

Gears writes to a separate showcase stream. The aggregation worker owns the stream used for detection.

## Project documentation

- [Architecture and Redis data model](docs/ARCHITECTURE.md)
- [Ingestion and dashboard API reference](docs/API.md)
- [SDK setup and application integration](INTEGRATION_GUIDE.md)
- [Integration scenarios](REAL_WORLD_INTEGRATION.md)
- [Tests and end-to-end checks](docs/TESTING.md)
- [HTTPS deployment, recovery, and Prometheus pilot](deployments/README.md)

Coverage includes the local demo, the SDK contract, and disposable qualification of the single-host stack. Detector quality on external workloads, production capacity, and distributed recovery require validation in the intended environment.
