# Single-host HTTPS deployment

This Compose deployment uses one Redis instance with append-only persistence and one detector worker. The ingress is the only service that publishes a host port. It binds to `127.0.0.1:8443` by default. Run it with a trusted certificate and a private or otherwise controlled ingress. Plan separate availability, load, and recovery tests before relying on it for production monitoring.

## Start the deployment

Provide these files under `deployments/tls` or set the corresponding path variables. Relative paths are resolved from `deployments/`.

| File | Override | Use |
| --- | --- | --- |
| `fullchain.pem` | `TLS_CERT_PATH` | TLS certificate and chain |
| `privkey.pem` | `TLS_KEY_PATH` | TLS private key |
| `htpasswd` | `DASHBOARD_AUTH_PATH` | Nginx Basic authentication password file |
| `sdk-api-key` | `SDK_API_KEY_PATH` | One strong random bearer key followed by an optional newline |

Keep the host directory containing credentials private. The mounted SDK key must be readable by collector UID 10001 and the password file by the Nginx worker. Files under `deployments/tls` are ignored by Git. Recreate the ingress after replacing a mounted certificate or dashboard password file.

From the repository root:

```bash
docker compose -f deployments/docker-compose.production.yml config --quiet
docker compose -f deployments/docker-compose.production.yml up -d --build --wait
```

Set `HTTPS_BIND_ADDRESS` and `HTTPS_PORT` to choose another listener. Use the dashboard username and password for the dashboard, alert and fingerprint reads, and the same-origin WebSocket upgrade. Use the bearer key for metric submission, `/config`, and the collector scrape at `/metrics`. The WebSocket requires an HTTPS `Origin` matching the request host. Collector `/health` is the unauthenticated readiness endpoint. Neither the dashboard nor the collector needs a public internal port.

Check collector health at `https://<certificate-hostname>:8443/health` and use the [API reference](../docs/API.md#dashboard-bff) for dashboard routes. The Compose health check probes BFF readiness separately from inside its container. Recreate the collector when rotating its mounted SDK key so its workers load the new key at startup.

Ingress limits SDK writes to 30 requests per second per peer IP with a burst of 60. Oversized requests return HTTP 413. Excess writes return HTTP 429. If a separate reverse proxy fronts this ingress, the limit applies to that proxy's connection address until a trusted client-IP configuration is defined.

The deployment starts no synthetic traffic. The detector reports outages from the first window. For partial failures and unusual traffic it first learns what is normal, from 60 observed windows by default, about 5 minutes of traffic. Set `TRAINING_TARGET` to change that, with at least four. Fewer windows means more false alerts. For a quiet service, raise `INTERVAL_SECONDS` from 5 so that each window holds at least 20 requests. Its fixed endpoint and status buckets represent a limited model contract. See the [detection rules](../docs/ARCHITECTURE.md#fingerprints-and-detection). Keep only one detector writer for a given checkpoint.

The deployment uses [Redis](https://hub.docker.com/_/redis), [Nginx](https://hub.docker.com/_/nginx), and [Gunicorn](https://pypi.org/project/gunicorn/27.0.1/). Kubernetes lives separately as an experimental template.

### Learn the baseline again

Do this when the detector learned during an incident, or when a service's normal error rate has changed for good. Stop the detector first, because it keeps the baseline in memory.

```bash
docker compose -f deployments/docker-compose.production.yml stop ai-service
docker compose -f deployments/docker-compose.production.yml exec -T redis-stack redis-cli HDEL anomaly-detector:v1 training usual_errors
docker compose -f deployments/docker-compose.production.yml start ai-service
```

It warms up again on the windows that follow, and still reports outages meanwhile. With the Prometheus overlay, the key is `anomaly-detector:v1:prometheus-system-fingerprints`.

## Prometheus pilot

Set `PROMETHEUS_URL` to a trusted, reachable Prometheus instant query endpoint ending in `/api/v1/query`. The collector queries cumulative `http_requests_total`. It looks for `status` or `code`, and uses `method` with `route` or `path` for recognized endpoint buckets. Series without a usable endpoint label can still contribute status and volume. Set `PROMETHEUS_JOB` to restrict collection to one monitored job.

For a protected source, mount the bearer token through a deployment override and set `PROMETHEUS_TOKEN_FILE` to its container path. For a private CA, mount its PEM certificate and set `PROMETHEUS_CA_FILE`. Both settings require HTTPS. The [qualification overlay](qualification/compose.yml) shows the mounts. Keep credentials out of the URL and the environment.

If switching an existing Compose project, stop its `aggregator` first. Then apply the overlay:

```bash
export PROMETHEUS_URL=https://prometheus.example.test/api/v1/query
export PROMETHEUS_JOB=example-app
docker compose -f deployments/docker-compose.production.yml -f deployments/docker-compose.prometheus.yml up -d --build --wait
```

Replace the example URL and job with the approved source. The provider stream and detector checkpoint are separate from the SDK-backed defaults. The dashboard shows `baseline`, `published`, `idle`, `empty`, `reset`, `provider_error`, `redis_error`, or `unavailable`. Empty responses, counter resets or series changes, and failed requests create no new window. The pilot rebaselines when needed and recovers on later valid observations. Polling and query timeouts default to five and three seconds respectively, with overrides `PROMETHEUS_POLL_SECONDS` and `PROMETHEUS_TIMEOUT_SECONDS` in the range (0, 60]. Live provider compatibility and capacity depend on the metric schema and require independent tests.

Version 1 detection uses endpoint and status shares plus request rate. The SDK stores latency for inspection. A latency model needs a new fingerprint version, measured latency coverage across its sources, and a separate labelled baseline.

## Snapshot and restore checks

For a test snapshot, ask Redis to save its current data:

```bash
docker compose -f deployments/docker-compose.production.yml exec -T redis-stack redis-cli BGSAVE
docker compose -f deployments/docker-compose.production.yml exec -T redis-stack redis-cli INFO persistence
```

After `rdb_bgsave_in_progress` returns to `0` and `rdb_last_bgsave_status` is `ok`, copy `redis-stack:/data/dump.rdb` to protected storage with `docker compose cp`.

Restore into a separate Redis instance at the same version using an empty data directory and an RDB filename configured for that instance. Start the isolated restore without an existing append-only file. Confirm expected alert IDs, sketches, and detector state before using the restored data. Test your recovery point and time objectives on representative data. The local smoke test verified snapshot loading and recovery of a known alert ID.

## Disposable qualification

The drill uses loopback port 18443 and generated credentials. It starts a real Prometheus server with a synthetic exporter, collects labelled clean and incident windows, applies an ingest workload, and promotes a local Redis replica. Use a fresh project name and volume for each full run. Ensure port 18443 is free.

```bash
qa_stage=$(python3 deployments/qualification/prepare.py)
qa_project="anomaly-plan-qa-$(date +%s)"
(
  cd "$qa_stage" && docker compose -p "$qa_project" --env-file fixture.env \
    -f deployments/docker-compose.production.yml -f deployments/docker-compose.prometheus.yml \
    -f deployments/qualification/compose.yml up -d --build --wait --wait-timeout 120
)
ANOMALY_QUALIFICATION_PROJECT="$qa_project" node deployments/qualification/check.mjs "$qa_stage"
```

The drill verifies that all 300 writes at an offered 20 per second are stored and records latency. It checks identical concurrent keyed requests produce one stored record and changed content returns 409. It then stops the primary, verifies unavailable history returns 503, and checks the original alert ID, saved keyed response, and a fresh write through the replica within 60 seconds. Keep the original primary stopped while the promoted Redis accepts writes. Cross-host replication, fencing, and automatic failover require a separate topology.

To rehearse an application rollback, record the last verified image IDs before upgrading. Point a disposable Compose override at the previous app images and bring those services up with `--no-build`. Keep the verified Redis endpoint and check HTTPS readiness and a known retained alert. Reapply the candidate images and check again. Restore data to a separate instance if a schema change makes the old application incompatible.

Stop the qualification stack with the same project and Compose files after the drill.

```bash
(
  cd "$qa_stage" && docker compose -p "$qa_project" --env-file fixture.env \
    -f deployments/docker-compose.production.yml -f deployments/docker-compose.prometheus.yml \
    -f deployments/qualification/compose.yml down
)
```

The command retains the disposable Redis volume. Use fresh volumes for an independent repeat. Keep the operator, DNS name, certificate renewal plan, capacity target, and recovery objectives with the rollout record for any later deployment.

## Qualification for a shared deployment

- Record the approved Prometheus job, counter labels, authentication, certificate chain, data scope, and owners. Verify idle traffic, source failures, series churn, and counter resets. Evaluate false alarms, missed incidents, and collection-to-display latency with representative labelled traffic.
- Size the Redis dataset and AOF for the target number of sources, sustained rate, and retry policy. Retention applies separately to streams and idempotency keys. A source sending 30 unique keyed writes per second can add about 2.59 million keys during the 24-hour retention period. Verify peak memory, persistence growth, expiry, and replay on a workload that covers that period.
- Rehearse alert catch-up and keyed write replay during restart, restore and failover against explicit recovery objectives. Include slow browsers and an idle interval beyond the ingress’s five-minute WebSocket timeout. Keep expected throughput, latency, and alert retention objectives with the evidence.
- Provision trusted DNS and TLS, credential rotation, dashboard and ingest access, and escalation ownership in the approved environment. Qualify fencing, networking, and checkpoint ownership separately for a distributed or Kubernetes deployment.
