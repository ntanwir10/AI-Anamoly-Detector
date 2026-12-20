# Implementation plan: detection and recovery

December 20, 2026. Closes the gaps left after PR #1, as found in [MAIN-RUNTIME-AUDIT.md](MAIN-RUNTIME-AUDIT.md).

**Where the work happens:** local branch `fix/detection-and-recovery`, cut from PR #1 (`863d67b`). PR #1 already fixes the critical defects on `main`, so this builds on it instead of repeating it. Nothing is committed, pushed or merged without the owner's say-so.

**How each step runs:** write the test, see it fail, make the change, see it pass, run the neighbouring suites, record the result here.

## Goals

1. A real outage always raises an alert, whatever the error code, traffic level or time since startup.
2. Partial failures raise an alert within about a minute.
3. Normal traffic raises few enough false alerts that people still read them.
4. The system recovers by itself when Redis loses its data.
5. Nothing unused or unsafe ships.

## What changed since the audit

The audit proposed a simple rule for partial failures. **That proposal is replaced.** It was tested on about 400 windows. Over a simulated day (17,280 windows of 5 seconds) it raises about 6,000 false alerts on a service with bursty errors. Two new gaps also turned up:

| ID | New gap | Evidence |
| --- | --- | --- |
| R7 | **An outage returning 504, 501 or 422 raises no alert, and is learned as normal.** Only 500, 502, 503 and 599 count as failures | PR code: 20 windows of 100% 504s gave 0 alerts. The same with 500s gave 20 |
| R8 | **The traffic baseline is learned once and never updated.** When route mix shifts or traffic drops for good, normal traffic keeps alerting | Simulated day: up to 6,963 false alerts with a fixed baseline, 6 to 29 when it follows recent traffic |

## Detection design

| Part | Rule | Why |
| --- | --- | --- |
| Outage | Half or more of requests fail, adding up to at least 5 failures over consecutive windows. Alerts at once, including during warm-up | One failed request on a quiet service is not an outage. Cuts quiet-service false alerts from about 45 a day to 0 |
| Partial failure | Share of server errors, or of client errors, is above normal by the largest of: 4 standard errors, 4 times its usual variation, or 2 percentage points. Needs at least 5 errors | Usual variation matters. Without it a bursty service gets about 2,000 false alerts a day instead of 15 |
| Unusual traffic | The existing Isolation Forest | Only this catches a sharp traffic drop, or all traffic moving to one route |
| Confirmation | Partial failure and unusual traffic need two windows in a row | Cuts false alerts at least tenfold on steady traffic, for 5 seconds of delay |
| Server error baseline | Learned during warm-up, then **fixed** | If it followed recent traffic, a slow failure would be learned as normal: 2 of 20 caught, against 20 of 20 |
| Traffic and client error baselines | Follow the latest windows that had no unusual server errors | Fixes R8. A fixed client error baseline gave about 9,000 false alerts a day when the share of 404s drifted from 5% to 15% |
| During warm-up | No baseline yet, so assume 10% server errors is the most that could be normal. Windows above that are not learned from | Fixes silence during warm-up, without learning an outage |

## Expectations

Measured by running the shipped code, not a prototype. Windows are 5 seconds, 60 training windows.

| Measure | Target |
| --- | --- |
| Total outage, 50 requests per window | Alert in the first window |
| Total outage during warm-up | Alert in the first window |
| Total outage, about 1 request per window | Alert within 5 failed requests |
| 20% or more failing | Alert within 3 windows in at least 95% of runs |
| 10% failing, 50 requests per window | Alert within a minute in at least 90% of runs |
| False alerts, steady traffic | 20 a day or fewer |
| False alerts, day and night traffic with shifting routes | 40 a day or fewer |
| Service with steady 1% to 5% errors | Finishes warm-up in under 6 minutes |
| Redis data loss | Counting again within 15 seconds, no restart |
| Dashboard image | No `node_modules`, not root |

## Steps

### Step 1. Count every error code (R7)
- `aggregator/aggregator.py` and `real-data-collector/prometheus_pilot.py`: error codes without their own feature count toward `400` or `500`. The 20-number format is unchanged, so stored data stays valid.
- `dashboard-bff/index.js`: report every status code seen, so an alert about 504s has visible numbers behind it.

### Step 2. Rebuild the detection rules (R1, R8)
- `ai-service/detector.py`: the design above. Alert text says which rule fired.
- The alert fields the dashboard relies on (`source: model`, `kind: rule` or `model`) do not change. Existing checkpoints keep working.

### Step 3. Recover counters (R2)
- Both collectors: when Redis answers but a counter is missing, recreate it, on a write and on a health check. Existing counters are never reset.

### Step 4. Remove dead code (R3, R4)
- Delete the enhanced collector's `/forward` route, `real_data_collector.py` and `config/real_data_sources.yml`.

### Step 5. Dashboard image (R6)
- Serve only the built files from the Nginx image the project already uses, as a non-root user. Drop the `serve` package.

### Step 6. Defaults and docs
- HTTPS stack: `TRAINING_TARGET` from 8 to 60 (5 minutes). The demo stays at 4.
- Update the docs to match, including the limits below.

### Step 7. Verify everything
- Every CI job, the Compose smoke test, the HTTPS drill, live checks and a review of the whole change.

## Tests by use case

| # | Use case | Expected | Where |
| --- | --- | --- | --- |
| 1 | Normal traffic | No alert | Unit, simulation, smoke |
| 2 | Total outage after warm-up | Immediate alert | Unit, smoke |
| 3 | Total outage during warm-up, or from the first request | Immediate alert, not learned | Unit, live |
| 4 | Outage returning 504, 501 or an unlisted code | Same as a 500 outage | Unit, live |
| 5 | 10%, 20%, 30% failing | Alert after two windows | Unit, simulation |
| 6 | Flood of 404s or 422s | Alert after two windows | Unit, simulation |
| 7 | Service that always has a few errors | Warms up, stays quiet, still alerts when it gets worse | Unit, simulation |
| 8 | Bursty error rate | Few false alerts | Simulation |
| 9 | Quiet service, one failed request | No alert | Unit, simulation |
| 10 | Quiet service, total outage | Alert by the fifth failure | Unit, simulation |
| 11 | One odd window, then normal | No alert | Unit |
| 12 | Slow failure over 30 minutes | Alert well before half of requests fail | Simulation |
| 13 | Day and night traffic, shifting routes, drifting share of 404s | Few false alerts | Unit, simulation |
| 14 | Traffic drops sharply, moves to one route, or client errors rise for good | Alert, then accepted as the new normal | Unit, simulation |
| 15 | Recovery after an incident | Alerts stop | Unit |
| 16 | Detector restart | Keeps its baseline, alerts again by the second window | Unit |
| 17 | Upgrade from PR #1's stored state | Works, no manual step | Unit |
| 18 | Corrupt, old-format or inconsistent windows | Ignored | Unit (exists), smoke |
| 19 | Redis loses all data | Both collectors recover without a restart | Unit, smoke, live |
| 20 | Redis is down or loading | 503, nothing recreated or reset | Unit |
| 21 | Enhanced collector `/forward` | 404, no outbound request | Unit |
| 22 | Dashboard image | Page and assets load, unknown path handled, not root, no `node_modules` | Live, drill |
| 23 | Restarts, replay, failover, login, rate limits | As before | Smoke, drill |

## Known limits, not fixed here

- **Lasting rise in server errors.** It keeps alerting until someone [accepts the new level](../../deployments/README.md#learn-the-baseline-again). In simulation, 1% rising to 3% for good gave about 2,000 alerts over the rest of the day, and rising to 6% gave about 8,300.
- **Quiet services with partial failures.** At 5 requests per window, a 20% failure is caught within 10 minutes in 72% of runs, and a 10% failure in 10%. At 10 per window: 88% and 25%. At 30 per window: 100% and 98%. Longer windows help (`INTERVAL_SECONDS`). Outages are not affected.
- **Traffic surges.** No version tested detects a 10 times rise. The Isolation Forest treats values beyond its training range like the edge of the range.
- **Errors that are already there during warm-up.** A service failing 20% from the start is learned as normal. The deployment guide shows how to make it learn again.
- **Error bursts lasting many windows** still cause a few hundred false alerts a day in simulation.
- **One alert per window.** A long outage fills the 100-alert history in about 8 minutes.
- **No latency, per-service detection or alert delivery** (Slack, email). Not built, and not part of this plan.

## Owner's decision

**R5, the Kubernetes file: deleted** on December 20, 2026. As written, it would have exposed the collector without a key, and it was never tested on a cluster. Git history keeps it.

## Results

All steps are done, and so is R5.

### Against the targets

Simulated with the shipped `consume()` code, 60 training windows. Two full days per traffic pattern, 40 runs per incident, each starting at a random time.

| Measure | Target | Result |
| --- | --- | --- |
| Total outage, 50 requests per window | First window | First window, 40 of 40 |
| Total outage during warm-up | First window | First window, 40 of 40 |
| Total outage, about 1 request per window | 5 failed requests | At most 5 windows |
| 20% failing | Within 3 windows in 95% of runs | 98%, worst case 5 windows |
| 30% failing | Same | 100% |
| 10% failing | Within a minute in 90% of runs | 100% |
| False alerts a day, steady traffic | 20 or fewer | 0 to 8 |
| False alerts a day, day and night with shifting routes | 40 or fewer | 5 to 8 |
| Steady 1% to 5% errors | Warm-up under 6 minutes | 5.4 minutes or less |
| Redis data loss | 15 seconds, no restart | 0.8 seconds under live traffic. A write in that gap gets a 503 and can be retried |
| Dashboard image | No `node_modules`, not root | Met. 650 MB down to 103 MB |

Patterns without a target:

| Pattern | False alerts a day |
| --- | --- |
| Share of 404s drifting from 5% to 15% over the day | 7 and 9 |
| Service with bursty errors | 18 and 19 |
| Traffic drops to a fifth for good | 11 and 17 |
| Error bursts lasting many windows | 501 and 605 |
| Server errors rising for good, from 1% to 3% | About 2,000. See known limits |

Failures creeping from 0 to 40% over 30 minutes were caught in 20 of 20 runs, at about 7% failing. All traffic moving to one route was caught in 2 windows, and a drop to a tenth within a minute. A 10 times surge was never caught.

### What testing caught along the way

- The first version learned from each odd window at once, so the next one looked normal and unusual traffic was never confirmed. The model now refits in batches.
- Automated review on PR #2 found that a flood of 404s or a traffic change could go unreported if it began just as a batch ended. Fewer alerts were raised the closer it began to that point, and a detector restart could hide it too. Earlier simulations missed this because every incident began right after warm-up. Now a new pattern must last a full batch before it is learned, and simulated incidents begin at random times. Server error alerts were not affected.
- The new client error rule used a fixed baseline, so a normal daily drift in 404s raised about 9,000 false alerts a day. Its baseline now follows recent traffic: 6 to 12 a day.
- The new dashboard server let browsers keep an old page after an upgrade. It now sends `Cache-Control: no-cache`.
- The first draft of the "learn again" instructions would have relearned the same bad windows. The documented command now keeps the detector's place in the stream.

### Checks run

- All CI jobs and the Compose smoke test, with the new data-loss step.
- The HTTPS drill: 7 of 7 incident windows caught, 0 false alerts in 7 clean ones, 300 of 300 writes stored, Redis failover in 17 seconds.
- 23 deliberate breaks of the new rules. A unit test caught each one.
- Live scenarios on the HTTPS stack, 12 training windows: 18 of 18 passed. They cover a 504 outage from the first second, steady errors, 25% failures, recovery, a 422 flood, a detector restart, relearning, full Redis data loss, access control and the dashboard.
- The dashboard in a browser during a 30% failure: alert within 8 seconds, reason shown, no console errors.

### Not tested

Real production traffic, a real Prometheus provider, long-duration load, mobile layout and screen readers. The rates above come from generated traffic, so confirm them on real data.
