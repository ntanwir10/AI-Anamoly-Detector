# Runtime audit of `main`, and fix plan

December 20, 2026. Tested `main` at `2dec141` and, the same way, PR #1 (`codex/remediation-qualification` at `863d67b`).

The earlier `PROJECT-AUDIT.md` (on the PR branch) covered this same `main` commit, but Docker and installs were blocked, so it was mostly source reading. Here everything was run in disposable containers from clean exports of both commits. No application code was changed.

## Verdict

- **`main` does not work as an anomaly detector.** It starts and looks alive, but alerts come from random noise the code adds itself, and it stops counting traffic after about four minutes.
- **PR #1 fixes nearly all of it** and passes its own checks here. It is open, mergeable and green in CI, with no review yet.
- **One core gap remains after PR #1.** It catches a total outage in the demo, but misses partial failures, and stays silent on busy services that always have a few errors. A fix is proposed below; its alert rule was tested in simulation.

## What was supposed to be built

From the original design plan and the `main` README.

| Intended | `main` | PR #1 |
| --- | --- | --- |
| Simulated services generating traffic | Works. `ERROR_PROB` is read but never used | Works, with seeded baseline / incident / mixed modes |
| Collector records calls in Redis sketches | **Stops permanently after ~126 requests** | Works (all 200 burst requests counted) |
| RedisGears builds a fingerprint every 5 s | Runs once, then restarts in a loop, writing wrong-sized vectors into the live stream | Optional separate demo. A Python aggregator does the real work |
| Model learns normal, flags anomalies | **Alert rate is about the same with or without an incident** | Total outage: first alert in 14 s. Partial failures: missed |
| Dashboard shows live alerts | Partly works, see defects | Works |
| Documented end-to-end test: force errors, see an alert | **Fails** | Passes |
| SDK ingestion APIs (`/api/metrics` etc.) | **404 in the default stack**: that collector is never started | Works with the `sdk` profile |
| Production deployment | **Compose file is invalid** and needs 10 files that do not exist | Single-host HTTPS stack passes its full drill |
| Datadog, New Relic, AppDynamics, Grafana, Splunk, Snowflake, etc. | Not built, or stores empty records as success | Prometheus only |
| Slack, PagerDuty, email, webhooks, alert rules, JWT/RBAC, Redis clustering, retraining | Not built | Not built. Slack, PagerDuty, Grafana and alert-rule claims are gone from the docs |

## Critical defects on `main`

**C1. Counting stops after about 126 requests** (about 4 minutes of demo traffic). Each request re-adds the same item to a Cuckoo filter until it hits its expansion limit. That error skips the two counter updates after it, in the same `try` block. Of 150 forced errors, 37 were recorded. `/health` stayed healthy, and the README calls this error expected and harmless. The earlier audit noted the shared `try` block but not that normal use triggers it. `data-collector/collector.py:158-170`, `README.md` Troubleshooting 3.

**C2. Detection is noise.** The aggregator adds random spikes to 15% of windows, plus random jitter to every count (`aggregator/aggregator.py:73-90`).

| Condition | Live: alerts / windows, two runs | Simulated alert rate, 40 runs, 10 min uptime |
| --- | --- | --- |
| No traffic at all | 7/41, 7/40 | 18.5% |
| Normal traffic | 0/41, 0/40 | 10.0% |
| Every request failing | 5/40, 0/40 | 10.8% |

Left running, the second all-failing stack reached 121 windows with no alert. Counts are also cumulative and never reset, so a new incident is diluted by history. The default stack trains on 4 windows, about 4 seconds. The simulation uses `main`'s own code but leaves out C1, so real behaviour is worse.

**C3. One Redis restart kills the AI service and dashboard backend.** Both exit and have no restart policy, so they stay down. Restarting the dashboard backend alone also loses all alert history, because it lives only in that process's memory.

**C4. Open by default.** All ports publish on every network interface with no authentication.
- Redis accepts commands from anyone who can reach port 6379, and RedisGears then runs Python as root in the container (confirmed with `id`).
- A crafted `/forward/` path makes the collector send requests to any host and port (confirmed against the dashboard backend).

## Other defects on `main`

| Area | Confirmed behaviour |
| --- | --- |
| Dashboard | With no data, shows changing random numbers with no label. Fingerprint panel is stuck on the first 10 records. Stored alerts list oldest first, so the newest are hidden. History loads from `localhost` whatever the host. Never reconnects after the backend returns. "Clear All" is undone by a reload |
| Enhanced collector | A flat payload as documented in `INTEGRATION_GUIDE.md` with status 500 is recorded as 200. Invalid input returns 500, sometimes after partly saving. `status_code: "banana"` is accepted. Batch drops logs, unknown types and range alerts but reports success. Raw log text goes into alerts. No size limit. `/config` and `/metrics` ignore the API key |
| JavaScript SDK | Express reports each JSON response twice, and never reports thrown errors or unmatched routes. Koa reports a 500 as 404. A 401 is sent 3 times and loses its status. Koa delays each user response 3 s when the collector is down |
| Python SDK | Middleware blocks the user's request for 30 s if the collector hangs |
| Tests | 9 of 22 Python tests can never run (decorator misuse). The JS unit and lint commands fail. One JS test failed in 1 of 4 runs. Integration tests pass or skip when the collector is down or returns 404. Docs claim 47 and 38 tests with 95% coverage. Actual: 22 and 31, with 66% and 74% |
| Provider collector | `${VAR}` placeholders are never filled in. Failed sources are stored as successful empty records. Nothing reads its output |
| Kubernetes | Passes a client dry run only. From reading: the secret's key is `api-key`, the app reads `API_KEY`, so a public load balancer would run without auth |
| Docs | Quick Start ingestion commands return 404. The Python quick start import fails. 16 `.env.example` settings are not referenced by any code or Compose file. Nothing answers on 8001 (Redis Insight). Throughput measured about 1,400/s on this laptop against a claimed 10,000+/s |
| Startup | Fixed container names and port 6379 clash with any leftover or other Redis container |

## What works on `main`

Images build and containers start. Request forwarding and its error handling, live WebSocket alerts, the alert count buttons, the enhanced collector's valid single-record calls and key check on writes, and both example apps (when pointed at the enhanced collector).

## PR #1, verified here

- All CI-equivalent jobs pass locally, including the Compose smoke test and SDK examples.
- C1 to C4 are fixed. It recovers from Redis and backend restarts with no page reload, keeps alert history, and returns 404 for the forwarding trick.
- The HTTPS drill passes: 300 of 300 writes stored, Redis failover in 17.6 s with the known alert intact.

Gaps that remain:

| ID | Gap | Evidence |
| --- | --- | --- |
| R1 | Detector may never finish warming up on a real service, and misses partial failures | Below |
| R2 | If Redis loses its data, counters are only recreated when the collector restarts. Health correctly reports 503 until then | Flushed Redis, no recovery in 8 s. Setup code runs only at startup |
| R3 | `data-collector/enhanced_collector.py:523` still has the C1 bug in its legacy `/forward` route. Not reachable in shipped configs | Source, and the route returns 404 |
| R4 | Unused `real_data_collector.py` and `config/real_data_sources.yml` are still there | Identical to `main` |
| R5 | The Kubernetes file still has its faults, though it is now labelled experimental | Only the header changed |
| R6 | The dashboard's final image ships all 891 `node_modules` entries, including the `react-scripts` build tool, and runs as root. `npm audit` lists 101 advisories (4 critical, 38 high). Not checked for real exposure | Image contents, `npm audit --omit=dev` |

**R1 detail: warm-up.** The detector raises no alerts until it has seen 8 windows with zero server errors, and a busy service rarely has one. Feeding its real `consume()` loop 7 clean windows and then 20 windows of 100% failures produced **0 alerts**. With 8 clean windows first, it produced 20.

| Service | Warmed up within 1 hour (40 simulated runs) |
| --- | --- |
| 50 requests per window, 1% errors | 40 of 40, median 1 minute |
| 50 requests per window, 5% errors | 40 of 40, median 8 minutes |
| 500 requests per window, 1% errors | 4 of 40 |
| 500 requests per window, 5% errors | **0 of 40** |

**R1 detail: partial failures.** Simulated with the PR's own detection code, 10 runs each, 50 requests per window, mixed routes, 8 training windows (its HTTPS default):

| Situation | Windows alerting today | With proposed rule |
| --- | --- | --- |
| Normal traffic (false alarms) | 8.5% | 0.0% |
| 10% of requests fail | 8.5% | 57.0% |
| 20% fail | 8.5% | 97.3% |
| 30% fail | 8.8% | 100% |
| 50% return 404 | 8.5% | 100% |
| Steady 5% errors, nothing wrong | 14.0%, after warm-up | 0.2% |

Because training windows contain no failures, the model never learns what a failure looks like. Only the fixed 50% rule catches outages. Its drill scores 100% because that incident crosses 50%.

## Fix plan

> **Superseded for R1.** Over a full simulated day, the alert rule below raised thousands of false alerts on a service with bursty errors. [IMPLEMENTATION-PLAN.md](IMPLEMENTATION-PLAN.md) has the design that replaced it, two more gaps (R7, R8), and results.

Do not fix `main` directly. That would redo PR #1 and conflict with it.

1. **Review and merge PR #1.** Resolves C1 to C4 and the table above, except R1 to R6. Upgrade note: the Redis volume and alert storage change, so start with fresh demo data.
2. **R1, detection.** In `ai-service/detector.py`:
   - First, accept windows with ordinary background errors into training, and apply the 50% rule during warm-up too. Otherwise the detector can stay silent through a total outage.
   - Alert when the share of 5xx/599 or 4xx responses exceeds the trained baseline by four standard errors, with at least 5 such requests. Keep the 50% rule.
   - Raise the HTTPS stack's `TRAINING_TARGET` from 8 to 60 (5 minutes, as the original plan said). In simulation this cut the model's false alarms from 8.5% to 1.0%. The demo can stay at 4.
   - *Done when* tests with fixed fingerprints of at least 50 requests show: an outage during warm-up alerts, a 1% and a 5% error service both finish warm-up, 20% failures alert in at least 90% of windows, and normal traffic in under 2%. Do not use the 5-request demo for this. It already alerts on 26% of windows at 30% failures by chance.
3. **R2, counters.** Recreate missing sketches when the health check finds them gone, in both collectors. *Done when:* flushing Redis recovers without a restart.
4. **R3 and R4, deletions.** Remove the legacy `/forward` route, the unused provider collector and its config.
5. **R5, Kubernetes.** Delete the file unless you plan to deploy there.
6. **R6, dashboard image.** Copy only `build/` into the final image and serve it as a non-root user. That removes the build tools from what runs. Replacing `react-scripts` can wait.

Build only if wanted: alert delivery (Slack, webhook), latency in detection, per-service detection, more providers. None exist today.

## Not tested

Real provider accounts, a real Kubernetes deployment, real production traffic, long-duration load, mobile layout and screen readers. `main`'s Compose file was run with loopback ports and without fixed container names, because port 6379 was in use and publishing open Redis to the network was not safe. Simulated rates use generated traffic, so confirm thresholds on real data.
