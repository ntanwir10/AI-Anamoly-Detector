# Claude verification handoff

## Express SDK and recovery follow-up

- Before the patch, the SDK regression reproduced the string `"1024"` in `payload_size`, with negative and malformed strings also reaching the metric. After the patch, all 42 JS SDK unit tests passed on Node 26.13.1. Check the hosted job for Node 20.
- The installable Express and Flask examples passed with a slow collector and again with an unavailable collector. The harness checks positive integer Express payload sizes delivered over HTTP, alongside final status, route templates, sanitized payloads, and one send for each tracked response.
- A fresh disposable project `anomaly-plan-qa-sdk` passed the authenticated Prometheus, HTTPS workload, and enhanced Redis drill. The synthetic run observed 6 true positives, 7 true negatives, zero false positives and misses, and 10 ms p95 window-end-to-alert. All 300 writes at 20/s persisted with zero failures, p50 10 ms and p95 15 ms. Two identical concurrent requests returned the original response and wrote once. Changed content returned 409. Manual promotion restored the saved response and original alert ID, with no extra write on retry, and a fresh write succeeded. Recovery took 17.468 seconds. A real Express response then stored one numeric 39-byte metric through authenticated HTTPS into promoted Redis.
- The [current branch runs](https://github.com/ntanwir10/AI-Anamoly-Detector/actions/workflows/checks.yml?query=branch%3Acodex%2Fremediation-qualification) are the authority for the newest head. The runs below verify earlier commits.

## Previously verified candidate

| Field | Value |
| --- | --- |
| Scope | Disposable staging only, using generated credentials, synthetic traffic, and isolated storage |
| Candidate | `0e8b12189601b5072da738c8850a35e0215ad077`, branch `codex/remediation-qualification` |
| Exact candidate CI | [Checks run 47609694898](https://github.com/ntanwir10/AI-Anamoly-Detector/actions/runs/47609694898), success |
| Previous candidate | `acf58636d8a601cd19edde297768fd6ca3fb9210), [Checks run 47609291300](https://github.com/ntanwir10/AI-Anamoly-Detector/actions/runs/47609291300), success |
| Original baseline | `2dec141b2e5ca0368b4653809957fe0985e471d8` on `main`, before remediation |

Both hosted runs passed the three JavaScript matrix jobs (BFF, dashboard, JavaScript SDK), the Python collector/SDK/Gears job, the pipeline job, SDK examples, Compose validation, and the live Compose smoke job. Hosted smoke uses real Docker services, isolated ports and storage, and Node 22. The checked-in staging drill and the manual HTTPS browser and app rollback checks were run separately.

## Disposable staging qualification

The full run used `anomaly-plan-qa` on loopback 18443. The checked-in [qualification setup](../../deployments/qualification) creates a clean staging copy and generated TLS, dashboard, ingest, and provider credentials. Operations were scoped to the disposable Compose project. No external provider or production target was used.

| Check | Observed outcome |
| --- | --- |
| Authenticated Prometheus | Prometheus v3.5.0 scraped synthetic cumulative counters. The collector queried the chosen job over HTTPS using a mounted bearer and private CA. Dashboard metrics showed finite 20-element v1 windows and detector transitions from idle to active. Stopping Prometheus surfaced `provider_error` and left the latest fingerprint unchanged. Collection resumed after valid observations returned and rebased. Idle inputs later surfaced as stale. |
| Synthetic detection | 14 labelled windows, seven distinct clean and seven incident. Observed 7 true positives, 7 true negatives, 0 false positives, and 0 false negatives. Fixture precision and recall each 100%. p95 from window end to retained alert was 5 ms. The incident crossed the explicit 50% rule, so this result does not isolate Isolation Forest quality. |
| HTTPS ingest workload | 300 requests at an offered 20/s. 300 accepted and 300 persisted, zero failures. Client p50 9 ms, p95 16 ms. This is the measured disposable workload. A separate deliberate burst above the ingress limit returned 429 while collector readiness stayed 200. |
| Manual Redis recovery | The first drill found a generic 500 for unavailable history. The patch in `0e8b121` changed it to 503 and added a regression assertion. On repeat, the driver waited for a specific alert to replicate, stopped the primary, observed 503, manually promoted the private replica, and re-pointed only the dependent services. The original retained alert ID and successful ingest returned in 17.653 seconds, within the 60-second fixture guard. |
| Browser reconnect | In isolated Chrome at 390 px, dashboard HTTP and WSS used the authenticated HTTPS origin. With BFF stopped, wrote a synthetic alert, restarted the BFF, and saw a reconnect plus `after` replay restore exactly one row with an affected service. Keyboard interactions selected 10, 25, 50, and 100. Dismissal was local and reload showed the retained event again. No uncaught page errors in the HTTPS browser exercise. |
| Application rollback | Started the previous locally verified BFF and dashboard images against the same preserved Redis, checked the known retained alert, then restored candidate images and checked the same ID. This exercised an application image rollback with the same retained-data contract. |
| Framework SDK examples | Installed from a clean copy with Node 20.20.2 and Python 3.13.18. Real Express and Flask served requests while a synthetic collector held an HTTP body/response and when the collector refused connections. The harness checked one bounded, sanitized metric per tracked response. |
| Provider unit suite | Seven fixtures passed at the latest checkpoint, including selected-job, protected HTTPS configuration, malformed data, and unavailable-source handling. |

## Earlier disposable HTTPS checkpoint

Project `anomaly-deploy-smoke` on loopback 8443 used private Redis 8.2.12, Gunicorn, Nginx and a trusted disposable certificate. Production Compose and its Prometheus overlay passed `config --quiet` and startup passed `up -d --build --wait --wait-timeout 90`.

- Basic authentication protected dashboard reads and the browser upgrade. A separate bearer authenticated the enhanced collector. Missing and wrong auth, cross-route credentials and a cross-origin WebSocket were rejected. A trusted same-origin session loaded history and metrics, showed provider status, and rendered a newly injected alert once without reload.
- JavaScript and Python opt-in SDK integration suites each passed two live HTTPS tests for health and a metric write. A mixed application/business/log batch persisted expected effects. Invalid mixed input produced no additional rows. Oversized JSON returned 413. Concurrent identical keyed submissions returned the same response and wrote once. Changed content returned 409. Synthetic raw log, metadata, and query fields were absent from retained telemetry.
- A disposable HTTP Prometheus mock produced finite fingerprints, detector warm-up, and an alert when cumulative 500 counters increased. Failure status was visible, the latest fingerprint stayed fixed, and valid observations resumed collection. This preceded the real Prometheus fixture in the full drill.
- `BGSAVE` produced an RDB copied into a network-isolated fresh instance using the same Redis image. A known retained alert was present at its original ID. The demo independently proved AOF recovery across a Redis restart.
- Current unit checkpoint recorded 39 JavaScript SDK tests, 21 Python SDK tests, and 11 collector tests. Integration tests were opt-in. The first HTTPS checkpoint ran six provider tests before the final suite grew to seven. The locked JS SDK runtime dependency audit reported zero with `npm audit --omit=dev` at that checkpoint. An earlier full-tree SDK install reported 25 advisory warnings (4 low and 21 moderate), including development tooling.

The earlier verification drivers were local temporary artifacts `verify-deployment.cjs`, `verify-prometheus.cjs`, `verify-browser.cjs` and a mock Compose override. The later local browser/rollback drivers were `verify-replay.cjs` and `verify-rollback.cjs`. Reproduce using newly generated fixture credentials and tracked drivers or the manual browser and rollback steps. The isolated deployment and qualification containers were stopped after the checks.

## Earlier default demo checkpoint

The initial audit could parse source and Compose, but Docker and dependency restrictions prevented live validation. Follow-up work started OrbStack and used a clean copy with fresh Redis data. It ran `docker compose -p anomaly-audit-baseline up -d --build --wait --wait-timeout 90`. The first build found the npm 10 React Scripts peer conflict with TypeScript 5. Pinning TypeScript 4.9.5 resolved the build under npm 10.8.2.

- All eight services started. The amd64 module image ran on the ARM host. Bloom and Gears were present. The generator produced clean measured traffic and the detector trained on four valid windows. The baseline watch stayed quiet. The incident fixture produced a detector alert with matching Redis IDs over HTTP and real WebSocket. Direct relay POST and sketch counts passed.
- Stopping the BFF, appending an alert during downtime, and restarting verified `?after=` recovered the exact ID. Restarting Redis preserved the same ID and `appendonly yes`. BFF metrics returned 503 during the dependency outage and recovered. Browser checks separately saw retained and live events on the loopback dashboard after recovery.
- The opt-in Gears command wrote one row to `gears-demo-fingerprints`. The optional loopback SDK profile rejected an unauthenticated write with 401. Both SDKs passed two live integration tests against that profile.
- The BFF integration tests ran against standalone Redis 8.12.0 with Node 20.18.1 and exercised downtime, discovery, retention, cursor bounds, rejected Redis commands, stale reader activity, and recovery. Four UI tests covered URL resolution, delayed hydration, interrupted replay, ordering, and deduplication. Tests also covered forwarding, aggregation, detector, seeded traffic, and isolated Gears output.
- Default and combined `sdk` plus `gears-demo` definitions validated. At this earlier checkpoint the old production file still failed fixed-name replica validation. Its replacement passed at the subsequent HTTPS checkpoint.

## Reproduce and record

1. Start with `git status --short --branch --untracked-files=all`, `git rev-parse HEAD`, and the latest [Checks workflow](../../.github/workflows/checks.yml) result for that commit. List every workspace-only change in the handoff.
2. Use the [repository testing guide](../../docs/TESTING.md) for local unit jobs, Compose config and the live demo smoke. Run the [SDK integration and framework tests](../../client-sdks/README.md) against a fresh local or disposable HTTPS target.
3. Follow the [disposable qualification commands](../../deployments/README.md#disposable-qualification). Use a fresh project after promotion. Keep the original primary stopped while the new primary serves writes. Run browser and app rollback drills separately if those areas change.
4. Record observed outcomes, source labels and workload sizes, versions, fixture scope, exact tested commit, and any blocked checks. Use the [remaining plan](FIX-PLAN.md#remaining-work) for external and release gates.

The isolated restore and recovery checks establish that the fixture could recover its sample. External TLS/DNS and monitoring, production security and operations approval, provider schema and representative detection accuracy, production capacity and recovery objectives, and distributed failover are unverified.
