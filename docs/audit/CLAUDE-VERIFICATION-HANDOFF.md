# Claude verification handoff

## December 6 qualification checkpoint

| Gate | Evidence |
| --- | --- |
| Hosted CI | All eight jobs passed for candidate `acf58636d8a601cd19edde297768fd6ca3fb9210`, including the live Compose smoke and SDK examples. Follow-up commits must have their own green run. [First hosted run](https://github.com/ntanwir10/AI-Anamoly-Detector/actions/runs/47609291300) |
| Authenticated Prometheus | A real Prometheus scraped the synthetic exporter, and the pilot queried the selected job through an HTTPS gateway requiring a bearer token and local CA trust. The detector reported idle and active states. Stopping and restarting Prometheus exposed its outage and recovered without creating false windows. Idle inputs later became stale. |
| Detector measurements | Seven labelled incident windows alerted and seven labelled clean windows stayed quiet. Precision and recall on this fixture were both 100%. p95 from window end to retained alert was 5 ms. The fixture is small and its incident crosses the 50% failure rule. |
| HTTPS ingest workload | All 300 writes persisted at an offered 20 requests/s. The run returned zero errors with p50 9 ms and p95 16 ms. This measures one bounded workload against the disposable ingress. |
| Recovery | The first drill surfaced a generic 500 on missing Redis history. The BFF now returns 503. The repeated drill observed the 503, promoted the replica, recovered the original alert ID, and resumed HTTPS writes in 17.653 seconds. The earlier checkpoint separately verifies an isolated snapshot restore. |
| Browser and rollback | In an isolated Chrome profile at 390 px, stopped the BFF, wrote an alert during the outage, and observed the same-origin WebSocket reconnect and `after` cursor replay. Its row appeared once, included the affected service, and survived a reload after local dismissal. Keyboard controls selected 10, 25, 50, and 100. The previous verified app images and the candidate both served the same retained alert during a rollback rehearsal. |
| SDK examples and provider tests | The Express and Flask examples passed from a clean copy with Node 20.20.2 and Python 3.13.18 while the collector held a request open and while it refused connections. The provider suite passed seven tests. |

The qualification drivers and Compose files are in [deployments/qualification](../../deployments/qualification). `prepare.py` creates a temporary copy and fixture credentials. The browser and app rollback drills used synthetic data and the prior locally verified app images. The user selected disposable staging. External provider onboarding and a real rollout remain separate gates.

## December 6, 2026 checkpoint

Verified the current working tree in OrbStack with the separate `anomaly-deploy-smoke` project and synthetic inputs. The original demo has its own Compose project and Redis volume. Repository HEAD remains `2dec141b2e5ca0368b4653809957fe0985e471d8`.

| Check | Observed result |
| --- | --- |
| Deployment | Production Compose and the Prometheus overlay both passed `config --quiet`. `up -d --build --wait --wait-timeout 90` started the private Redis 8.2.12 deployment with Gunicorn and Nginx on loopback port 8443. TLS requests used a trusted disposable certificate. Dashboard reads used Basic auth, ingest used a separate bearer key, and cross-origin WebSockets returned 403. The `verify-deployment.cjs --rate-only` burst returned 429 while readiness remained available. |
| Ingestion and SDKs | Verified mixed application, business, and log batch effects against Redis. Invalid mixed input left stream lengths unchanged, a large body returned 413, and two concurrent copies of a keyed request returned the same saved response and wrote once. Changed content returned 409. Raw synthetic private fields were absent from persisted streams. Both SDK integration suites passed two tests each through HTTPS. |
| Restore | Created an RDB with `BGSAVE`, copied it from the fixture, and loaded it using the same Redis image in a network-isolated fresh container. The retained alert was present at its original Redis ID. The December 5 checkpoint separately verifies append-only recovery across a normal restart. |
| Prometheus pilot | Applied the overlay with a disposable HTTP mock serving cumulative counters. Observed finite version 1 fingerprints in the HTTPS dashboard APIs, a clean detector warm-up, and an alert when the source began returning increasing 500 counters. During an upstream failure the dashboard API reported `provider_error` and the latest fingerprint stayed fixed. Collection recovered after valid observations returned. |
| Browser | A separate Chrome profile trusted the disposable certificate by its public-key pin. At a 390 px viewport, the authenticated dashboard opened, used same-origin HTTPS history and metrics plus WSS, showed Prometheus status, rendered a newly injected alert once without reload, and supported keyboard selection of the alert limit. No uncaught page errors. |
| SDK and collector unit tests | JavaScript SDK passed 39 with opt-in integration skipped. Python SDK passed 21 with two integration tests deselected. Collector passed 11. The Prometheus adapter passed six tests including an HTTP fixture. `npm audit --omit=dev` reported zero advisories in the locked JavaScript SDK runtime dependencies. Prior full-tree audit warnings include SDK developer tooling. |

The disposable drivers are `the disposable deployment workspace/verify-deployment.cjs`, `verify-prometheus.cjs`, and `verify-browser.cjs` in the same directory. The temporary `deployments/prometheus-fixture.yml` connects the mock. The drivers use generated local credentials and snapshots. Replace these with fresh fixtures on another runner. The disposable HTTPS and Prometheus containers were stopped after verification. See the [deployment guide](../../deployments/README.md) for credential paths and startup.

Hosted CI, a real provider, representative capacity and detection-quality checks, and cluster-level recovery or failover remain open. The smoke restore demonstrates that this snapshot loads. It does not measure a production recovery objective.

## December 5, 2026 checkpoint

Candidate is a worktree based on `2dec141b2e5ca0368b4653809957fe0985e471d8`. Capture the candidate SHA and dirty files before reproducing results. The [project audit](PROJECT-AUDIT.md) records baseline evidence. The [implementation handoff](CLAUDE-IMPLEMENTATION-HANDOFF.md) records the new contracts and remaining work.

| Check | Observed result |
| --- | --- |
| Clean Docker build and startup | Started OrbStack, copied current service sources into `the disposable demo workspace` without host dependency directories, and ran `docker compose -p anomaly-audit-baseline up -d --build --wait --wait-timeout 90`. All eight default services started. A first build exposed that npm 10 rejected the original TypeScript 5 peer. Pinning TypeScript 4.9.5 produced a clean build with npm 10.8.2. |
| Live pipeline | With fresh Compose Redis data, Bloom and Gears modules loaded. The generator produced measured baseline traffic, the model warmed up from four clean windows, fingerprint responses contained finite 20-element vectors, and retained alerts remained empty over the baseline check. Switching `DEMO_MODE=incident` delivered a model alert with matching Redis IDs over real WebSocket and HTTP. Basic collector POST forwarding and sketch counts also passed. |
| Live alert persistence | Stopped only the disposable BFF, appended one synthetic alert, brought the BFF back up, and retrieved the missed alert using `?after=` on the previous ID. Restarted Redis and retrieved the same alert after recovery. Verified `appendonly yes`. Metrics returned 503 during the dependency outage and recovered. |
| Live optional profiles | `docker compose --profile gears-demo run --build --rm redis-gears` wrote exactly one row to `gears-demo-fingerprints` using the real module. Started the loopback `sdk` profile with a synthetic bearer token. An unauthenticated write returned 401. JavaScript and Python opt-in suites each passed two live tests for health and a metric write. |
| Browser | Loaded the built dashboard in an isolated Chrome context at `http://127.0.0.1:3001`. After Redis recovered, reloaded and saw the WebSocket connected, the retained replay event, model alerts, and measured sketch counts. The post-recovery console had no errors or warnings. A second synthetic alert appeared live without a page reload. |
| Targeted regressions | The BFF integration suite with standalone Redis 8.12.0 and Node 20.18.1 covered downtime, restart, retention, cursor bounds, permission failures, stalled Redis, and recovery. Four dashboard tests cover the delayed history race, an interrupted replay, deduplication, ordering, and HTTP/HTTPS endpoints. The collector, aggregator, detector, and traffic tests passed. SDK unit runs passed 29 JavaScript tests and 20 Python tests. The SDK lock installation reported 25 JavaScript advisories, 4 low and 21 moderate. |
| Configuration | Default and combined `sdk` and `gears-demo` Compose configurations validated. Production Compose still fails on fixed container names paired with replicas. |
| Pending | Production configuration, real HTTPS ingress, hosted CI, provider integrations, model quality under representative traffic, production-grade Redis recovery, and the SDK batch and middleware contracts remain open. |

The disposable smoke driver is `the disposable demo workspace/verify-compose.cjs`. It used only synthetic data and a temporary loopback SDK key. It assumes a fresh demo volume for its zero-alert baseline. Use an isolated project and fresh storage for a repeat run. Compose has fixed demo container names, so use non-conflicting fixtures. Keep existing user Redis data whenever recreating a demo.

## Reproduce the remaining checks

1. Run `.github/workflows/checks.yml` for the candidate. For local checks, use the locked npm manifests, the Python SDK pinned test requirements, and `ai-service/requirements.txt` for the model fixtures. The BFF suite starts its own Redis and requires local socket access.
2. Verify browser reconnect and cursor replay through a real HTTPS reverse proxy. Unit tests verify URL selection, and local HTTP browser and WebSocket tests verify the implementation. Test keyboard and mobile interaction after the proxy and UI support are finalized.
3. Add contract checks for all enhanced routes, mixed invalid batches, idempotent retry, slow-collector backpressure, and exactly one Express metric per response. Include rejected bearer tokens and fragile dependencies. The current live SDK checks cover health and one application metric per SDK.
4. For provider and production changes, verify one mock provider end to end and run config, build, ingress, restore, and failover checks against the selected disposable deployment target.

Record exact commands, runtime versions, inputs, and pass, fail, or blocked outcomes for the next candidate.
