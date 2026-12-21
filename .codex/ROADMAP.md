# Roadmap: from demo to something teams plug in

December 20, 2026. Based on the code on `main` (`e6da9ba`), measurements with the shipped detector, and the documentation linked at the end.

## Recommendation

**Lead with a deployment check, not the dashboard.** One small container or command that runs after a deploy and answers "did errors go up?" with pass, fail or not enough data. Every pipeline can run a command and read its exit code.

As a monitoring dashboard, this project competes with tools companies already pay for, and Grafana publishes a free anomaly detection framework that runs inside Prometheus with no extra systems [1]. As a small check that needs no platform, it has a clear job.

**Phase 2 below is built,** in [deploy-check](../deploy-check/README.md), with measured accuracy. On services with steady errors and at least 1 request per second, about 0.1% of healthy simulated deploys failed and every rise to 10% errors was caught. On services with bursty errors, 2% to 4% of healthy deploys failed.

## What blocks adoption today

| Blocker | Evidence |
| --- | --- |
| **No licence** | The public repository has none, so companies generally have no permission to use it [2]. `package.json` says MIT, but there is no licence file |
| **Nothing to install** | No published images, packages or releases. Users must clone and build |
| **Cannot tell services apart** | All traffic is one stream. In a 1,000 requests/s fleet, a service with 1% of the traffic failing completely was caught in 50% of runs, and the alert cannot name it |
| **Only knows the demo's routes** | Seven route names are written into four files. Other routes count toward volume only |
| **Alerts go nowhere** | Only to its own dashboard. A long outage adds one alert every 5 seconds and fills the 100-alert history in about 8 minutes |
| **One Prometheus metric name** | Only `http_requests_total`. OpenTelemetry's standard metric appears as `http_server_request_duration_seconds_count` [3] |
| **Needs special Redis commands** | Counters use `CMS.*`. The commands AWS lists for ElastiCache are `BF.*` only [4], so check any managed Redis first |
| **Cannot be monitored itself** | The detector and aggregator expose no metrics |

## Phases

Each phase is useful alone. Sizes are relative: S, M, L.

### 1. Make it usable at all (S)
- Add a licence. MIT matches `package.json`. Apache 2.0 adds a patent grant, which some legal teams prefer. **Owner's choice.**
- Publish versioned images for Intel and ARM from CI, with a changelog and a security contact.
- Pick a name before publishing. The repository name misspells "anomaly", and package names are hard to change later.

*Done when* a stranger can run it with one command, without cloning.

### 2. Deployment check (M), the main feature: built
See [its guide](../deploy-check/README.md) for options, pipeline examples and limits. It differs from the first proposal in three ways:

- **It has its own rule for what is normal,** not the detector's. The detector's version missed most rises to 5% errors at 1 request per second. The margin above normal is the same.
- **It says "can't tell"** when errors were very uneven before the deploy. Both early versions passed a release failing 30% of requests in that case.
- **The bar of under 1% healthy deploys blocked is not met for bursty services.** No variant tested reached it.

**Replay** judges past deploys from Prometheus history, and measures false alarms at times when nothing was deployed.

*Still open:* a replay on a real service's history, real Argo Rollouts and Flagger clusters, and a published image, which waits for phase 1.

### 3. Per service, any route (M)
- One window, baseline and alert per service. Name the service and the routes that changed.
- Routes from a small config file or learned from traffic, with a fixed limit.
- Accept the OpenTelemetry metric names.
- Consider plain Redis counters instead of sketches. With a bounded list of routes they are exact and work on any Redis. **Owner's choice,** because the sketches were the point of the original challenge.

*Done when* the fleet test above catches a 1% service in every run, and names it.

### 4. Alerts where people already look (S to M)
- One incident with a start, an end and a count, instead of an alert every 5 seconds.
- Send to a signed webhook and to Alertmanager. Alertmanager already reaches Slack, PagerDuty and email, so do not build those.

*Done when* a 30 minute outage gives one notification and one "resolved".

### 5. Run it on a platform (M to L)
- Helm chart, tested on a real cluster in CI.
- `/metrics` for every component, including windows behind and time since the last one.
- Two detectors with one active, so a restart is not a gap.
- Single sign-on through the existing ingress, not custom login code.

*Done when* killing the active detector during an outage loses no alert.

### Later, only if users ask
Latency detection, an OpenTelemetry receiver, separate teams in one install, audit logs.

## What not to build

- **More provider integrations.** Accepting counts and Prometheus covers most of them.
- **More custom SDKs.** OpenTelemetry already instruments most frameworks. Keep the existing two.
- **A bigger dashboard.** Teams will look in Grafana.
- **The RedisGears demo.** Retire it, along with its CI step. Detection does not use it.

## Risks

- **All accuracy figures are simulated.** Replay a real service's past deploys before letting the check block anything.
- **A pipeline check that blocks wrongly gets removed.** Keep false blocks rarer than flaky tests.
- **Low-traffic services.** Below about 1 request per second, 5 minutes is too short. The check should say "not enough data", not pass.

## Sources

1. [Grafana: promql-anomaly-detection](https://github.com/grafana/promql-anomaly-detection)
2. [Choose a License: no licence](https://choosealicense.com/no-permission/)
3. [OpenTelemetry: HTTP metrics](https://opentelemetry.io/docs/specs/semconv/http/http-metrics/) and [Prometheus: using OpenTelemetry](https://prometheus.io/docs/guides/opentelemetry/)
4. [AWS: Bloom filters in ElastiCache](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/BloomFilters.html)
5. [Argo Rollouts: analysis](https://argo-rollouts.readthedocs.io/en/stable/features/analysis)
6. [Flagger: webhooks](https://docs.flagger.app/usage/webhooks)

These were read through search summaries. Check the details against each page before building on them.
