# Deployment check

Answers one question after a deploy: **did errors go up?** It compares the share of 5xx and 4xx responses before and after, and needs no Redis, dashboard or training. It is one Python file with no dependencies. It needs Python 3.8 or later and is tested on 3.9, 3.13 and 3.14. An older Python stops with exit code 1, which looks like a failed deploy.

```bash
python3 deploy-check/anomaly_check.py --before 1000/100000 --after 45/900
```

```text
FAIL: errors were 5.0% of 900 requests after the deploy, 1.0% of 100,000 before. Fails above 3.0%.
```

| Exit code | Meaning |
| --- | --- |
| 0 | Pass |
| 1 | Fail. Errors went up |
| 2 | Can't tell. Too little traffic, no traffic at all, or errors were already too uneven |
| 3 | The check could not run. Wrong option, or Prometheus unavailable |

Anything but 0 stops most pipelines. Keep it that way for 2 as well, unless the service is often idle: **a service that went down completely can also report no traffic.**

## With Prometheus

Wait until the new version has served traffic for about 5 minutes, then run:

```bash
python3 deploy-check/anomaly_check.py --prometheus https://prometheus.example --selector 'job="checkout"' --rollout 2m
```

This compares the last 5 minutes with the 30 minutes before the rollout. `--rollout` is how long the deploy took. That time is left out, because old and new versions were mixed.

| Option | Default | Use |
| --- | --- | --- |
| `--selector` | all requests | Which service, as Prometheus label matchers |
| `--before`, `--after` | `30m`, `5m` | Time windows, at least `10m` and `2m`. History is read in whole 2-minute steps |
| `--metric` | `http_requests_total` | Request counter |
| `--status-label` | `status` | Label holding the HTTP status |
| `--min-requests` | `100` | Needed on each side before it will pass |
| `--server-errors-only` | off | Ignore 4xx |
| `--replay` | off | Judge past deploys instead, see below |
| `--json` | off | Print JSON |

For OpenTelemetry metrics, add `--metric http_server_request_duration_seconds_count --status-label http_response_status_code`.

Prometheus must collect the metrics at least once a minute. With longer gaps the check usually can't tell.

Set a bearer token with `PROMETHEUS_TOKEN` or `PROMETHEUS_TOKEN_FILE`. It is sent over https only, and never to a redirect.

## Try it on past deploys first

Replay shows what the check would have said about deploys you already made, using the history in Prometheus:

```bash
python3 deploy-check/anomaly_check.py --prometheus https://prometheus.example --selector 'job="checkout"' --rollout 2m --replay deploys.txt
```

`deploys.txt` has one deploy per line: when it started, then `good` or `bad` if you know, then a name. Only the time is required.

```text
2026-12-17T09:56:00Z bad v3 10% server errors
2026-12-17T10:36:00Z good v3.1 rollback
2026-12-17T17:05:00Z v4
```

Two ways to make that list:

```bash
gh api --paginate "repos/OWNER/REPO/deployments?environment=production" --jq '.[] | "\(.created_at) \(.ref)"' > deploys.txt
```

```bash
git for-each-ref refs/tags --format='%(creatordate:iso-strict) %(refname:short)' > deploys.txt   # If tagging starts a deploy.
```

The result, shortened, for five days of generated traffic:

```text
2026-12-17 09:56 UTC  FAIL    v3 10% server errors  (server errors 1.0% -> 9.6%)
2026-12-17 10:36 UTC  PASS    v3.1 rollback

21 deploys: 18 pass, 3 fail, 0 can't tell.
Known bad: 3 of 4 caught. Known good: 0 of 17 wrongly failed.
With no deploy: 1 of 100 failed, 0 can't tell. Each one is a false alarm, unless something else broke then:
  2026-12-18 00:34 UTC  FAIL      (server errors 1.0% -> 15.1%)
```

**"With no deploy" is your real false alarm rate.** The same check runs at up to 100 moments between deploys, when nothing shipped. You need no list of good and bad deploys for it. List every deploy, because a missing one counts as quiet time. Here the one failure was an unrelated incident, and the missed bad deploy raised errors from 1% to 2%, which is below the limit.

Replay exits with 0 when it finishes, whatever it found. It sends 8 queries per moment, one at a time, and stops with exit code 3 if one of them fails.

## Without Prometheus

Pass `errors/requests` from any source, such as a log query or a vendor's API. Give several earlier periods if you can. The check then learns how much errors normally vary and raises fewer false alarms:

```bash
python3 deploy-check/anomaly_check.py --before 3/900 12/910 4/880 9/905 --after 14/900
```

## In a pipeline

**GitHub Actions**

```yaml
- run: sleep 300
- uses: ntanwir10/AI-Anamoly-Detector/deploy-check@main   # Pin a commit in real use.
  with:
    prometheus-url: https://prometheus.example
    prometheus-token: ${{ secrets.PROMETHEUS_TOKEN }}
    selector: job="checkout"
    rollout: 2m
```

It sets the output `result` to `pass`, `fail`, `unsure` or `error`, for example to trigger a rollback. `allow-unsure: 'true'` lets the job pass when the check can't tell.

**Any shell, GitLab CI, Jenkins, cron**

```bash
python3 anomaly_check.py --prometheus "$PROMETHEUS_URL" --selector 'job="checkout"' || ./rollback.sh
```

That also rolls back on 2 and 3. Test for exit code 1 to roll back only on a clear failure.

**Container.** No image is published yet, so build your own with `docker build -t deploy-check deploy-check`. It runs without root and takes the same options.

**Argo Rollouts**, as a Job. Exit code 0 counts as success.

```yaml
provider:
  job:
    spec:
      backoffLimit: 0
      template:
        spec:
          restartPolicy: Never
          containers:
            - name: deploy-check
              image: registry.example/deploy-check:1
              args: ["--prometheus", "http://prometheus.monitoring:9090", "--selector", "job=\"checkout\""]
```

**Flagger**, as a webhook. Run the container with `--prometheus ... --selector ... --listen 0.0.0.0:8080` and point a `rollout` webhook at it. It answers 200 for pass, 409 for fail and 503 when it can't tell or could not run. `/healthz` is for probes. It has no login, so keep it inside the cluster. Nothing in a request can change what it checks.

This mode does not know when the deploy happened. Each call compares the last 5 minutes with the time before that, so calls in the first 5 minutes mostly see the old version. In a rollout much longer than that, the new version's own errors become part of "before".

It compares the whole service over time, not a canary against the stable version. While a canary gets 10% of the traffic, its failures are diluted to a tenth.

## How it decides

It fails when there are at least 5 errors, and their share is above normal by the largest of 4 standard errors, 4 times the usual variation, or 2 percentage points. A rise from 1% to 2.5% therefore passes. Read the "Fails above" number before trusting a pass.

Simulated results, 2,000 deploys per cell, 30 minutes before against 5 minutes after:

| Service | Traffic | Healthy deploys failed | Caught at 5% errors | At 10% | At 30% |
| --- | --- | --- | --- | --- | --- |
| Steady 1% errors | 10 requests/s or more | 0% | 100% | 100% | 100% |
| Steady 1% errors | 1 request/s | 0.1% | 87% | 100% | 100% |
| Steady 1% errors | 1 request every 5 s | 0%, always "can't tell" | 17% | 68% | 100% |
| Bursty, 2% on average | 1 request/s or more | 2% to 4% | about 30% | about 70% | 97% or more |
| Bursty, one count before | 1 request/s or more | 6% to 7% | 40% to 54% | 79% to 90% | 99% or more |

These rates are for one kind of error with exact counts. By default 5xx and 4xx are both checked, so expect up to twice as many healthy deploys to fail. Use `--server-errors-only` if your 4xx rate jumps around, for example because of bots.

Real traffic is messier. [Replay your past deploys](#try-it-on-past-deploys-first) before letting it block anything.

**What has been tested,** with generated traffic only: the command, replay, container and HTTP mode against a real Prometheus server, including replaced instances, many routes, 15 and 60 second scrape intervals, and OpenTelemetry names. Counters that first appear after a deploy are counted from zero, because the usual `increase()` query missed over half the errors on a quiet service with 20 routes. A missed scrape or an in-place restart is counted correctly too. If Prometheus starts collecting from a server that was already running, or lost it for over 30 minutes, that server's whole history counts as new. The GitHub Action runs in this repository's CI. The Argo Rollouts and Flagger examples follow their documentation and have not been run on a cluster.
