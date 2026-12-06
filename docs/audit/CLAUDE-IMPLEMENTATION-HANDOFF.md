# Claude implementation handoff

## December 6 qualification checkpoint

The candidate is on `codex/remediation-qualification`. The user selected disposable staging. The repository's default branch and real production infrastructure were outside the qualification. Continue from the latest hosted CI run for this candidate branch and the [newest verification checkpoint](CLAUDE-VERIFICATION-HANDOFF.md).

- `tests/compose-smoke.mjs` and its Compose override run the real demo pipeline in hosted CI with isolated ports and clean storage. The workflow also runs the installable Express and Flask examples against an intentionally slow and unavailable loopback collector.
- The BFF and dashboard expose detector `idle`, `warming_up`, `active`, `stale`, and `unavailable` status separately from transport health. Alerts carry `kind`, optional validated `service`, and for detector alerts, the associated `fingerprint_id`. A history request returns 503 when Redis is unavailable. Historic records retain their IDs and previous source values.
- The Prometheus pilot accepts a job filter, mounted bearer token, and private CA for HTTPS. The disposable overlay runs a real Prometheus with synthetic counters. Version 1 detection still uses endpoint and status shares plus request rate. Latency is kept in ingestion pending a separately versioned model with measured source coverage and a labelled baseline.
- The [deployment guide](../../deployments/README.md) describes a reproducible qualification setup, scoped manual Redis promotion, and rollback. This is the supported single-host path. Distributed failover, Kubernetes, external DNS and production recovery and capacity commitments are separate from the disposable target.

## December 6, 2026 checkpoint

The candidate remains a local worktree based on `2dec141b2e5ca0368b4653809957fe0985e471d8`. Include untracked files when moving the candidate. This checkpoint supersedes earlier notes about unsupported SDK batches, absent Prometheus wiring, and invalid production Compose.

| Area | Current implementation |
| --- | --- |
| SDK ingestion | Single and batch routes share validation and writes. JSON is limited to 256 KiB and batches to 100 records. Invalid batches leave Redis unchanged. An optional printable `Idempotency-Key` replays the original response for 24 hours and conflicts return 409. Redis serializes the marker and writes. An unexpected Redis command failure can leave partial effects and an existing failure marker prevents a keyed retry from writing again. The collector drops raw log bodies and context, business metadata, and query strings before persistence. |
| SDK middleware | Express and Koa record one completed response and use its final status. JavaScript allows up to 32 outstanding sends per client and reuses a POST ID across transient failures. Python queues up to 32 waiting records per middleware and uses one background sender. Both drop incoming records when full and can lose pending metrics during shutdown. |
| Single-host deployment | `deployments/docker-compose.production.yml` now selects private persistent Redis, the authenticated enhanced collector under Gunicorn, the worker and dashboard, and an Nginx HTTPS ingress. SDK bearer auth uses a mounted secret file and fails closed when required. The dashboard uses Basic auth with same-origin WebSocket checks. The ingress bounds SDK bodies and write rate. The [deployment guide](../../deployments/README.md) describes the required files, backup verification, and runner boundaries. The existing Kubernetes manifest is labeled experimental. |
| Provider pilot | `deployments/docker-compose.prometheus.yml` selects the Prometheus fingerprint stream and a separate detector checkpoint. The pilot polls cumulative `http_requests_total`, validates observations, and publishes finite measured windows or an expiring source status. The BFF and dashboard show provider status. The supported mock exercise includes baseline, incident, source outage, and recovery. |

The single-host Compose target is the tested deployment path. Any public or shared deployment still needs a real DNS and certificate setup, access review, production-grade recovery planning, and representative load and detector-quality testing. Kubernetes, multiple detector workers, and high availability remain outside the verified target. Live provider schemas and upstream authentication need validation before onboarding a real provider. See the [verification checkpoint](CLAUDE-VERIFICATION-HANDOFF.md) for exact tests.

## December 5, 2026 checkpoint

Work is in `the repository root` on local `main`, based on `2dec141b2e5ca0368b4653809957fe0985e471d8`. The candidate is a set of working-tree changes, including new untracked tests, lockfiles, and workflow files. Start with `git status --short --branch --untracked-files=all` and `git diff`. Use the [verification handoff](CLAUDE-VERIFICATION-HANDOFF.md) for execution evidence and the [audit](PROJECT-AUDIT.md) for baseline findings. The ignored architecture plan is historical context.

| Backlog | Implemented |
| --- | --- |
| DASH-1/2/3 | The BFF reads `anomaly-alerts` for both retained history and live fan-out. It uses Redis IDs and UTC time, retains the WebSocket `ts` alias, serves newest-first history with an exclusive `after` cursor, and closes live sockets when the stream reader becomes unavailable. The dashboard reconnects, replays with its last synchronized cursor, merges by ID, and keeps the newest 100. Dismissal is local to the visit. The shared backend origin supports same-origin HTTPS routing when the proxy forwards `/api/anomalies`, `/redis-data`, and `/ws`. Metrics now distinguish Redis errors, unavailable topology, and empty data. |
| DEMO-1/2, PIPE-1/2/3/4 | Default demo sends clean baseline traffic and supports an explicit incident mode and reproducible mixed mode. The collector preserves query strings, supported request bodies, and end-to-end headers. Its readiness checks the required sketches. Request counts survive topology failures and record upstream failures as 599. The aggregator writes observed version 1 windows with 20 features and a 600-entry cap. The detector rejects malformed or old shapes, warms on at least four clean windows, and keeps a checkpoint and training vectors in Redis. The demo has a 50% observed failure rule alongside the fitted model. The model cutoff includes the clean training scores and a floating-point tolerance. Opt-in RedisGears writes to its own capped stream. |
| SAFE-1, DEP-1 | Published ports bind to loopback. Redis is internal and uses a named local volume with append-only persistence. The Redis module image is pinned and ran under amd64 emulation on the test ARM host. Forwarding is limited to the configured demo upstream. BFF and retained rule alerts omit raw application log contents and business values. |
| INT-1, TEST-1 | The opt-in `sdk` Compose profile serves the experimental enhanced collector on loopback port 5001, with optional bearer authentication through `ANOMALY_API_KEY`. The two SDKs run unit tests by default and require an explicit collector URL for integration. Both live SDK suites passed against the profile with a test key. Dashboard and BFF Docker builds use locked installs. TypeScript 4.9.5 explicitly satisfies the React Scripts peer dependency under npm 10. CI definitions cover Compose, the SDKs, collectors, dashboard, generator, and detector fixtures. |
| DOC-1 | The Quick Start explains the baseline and incident modes, retained stream, and optional Gears and SDK profiles. The SDK guide records prerequisites and the exact opt-in integration commands. Wider production and provider claims still need review. |

## Contract and migration

- Alert producers now append to `anomaly-alerts` with `MAXLEN = 100` and fields `message`, `severity`, and `source`. The internal `PUBLISH alerts ...` entry point was replaced. The HTTP and WebSocket transports share Redis IDs and the existing message and UTC timestamp fields.
- New `system-fingerprints` rows contain `schema_version`, the start and end of the window, its observed sample count, and a JSON vector. Old rows remain in a reused store until trimmed. The detector skips them. A running Gears container from older Compose can keep writing legacy rows until stopped.
- Default Compose now uses a named Redis volume. If upgrading an existing demo with a Redis mount that contains data you need, identify and preserve that mount before changing Compose. The isolated verification stack used new synthetic data.
- The detector checkpoint assumes one active detector worker. This demo result does not establish model quality, distributed ownership, or high availability.

## Continue here

1. **Complete SDK ingestion.** Validate single and batch records before writes, make accepted batch effects match the single-record routes, define idempotency and size limits, and validate authentication and backpressure. Fix duplicate Express telemetry and blocking middleware. The new profile verifies a health and application-metric path only.
2. **Integrate one real provider.** Start with a mock and explicit source health, then normalize its metrics into the fingerprint path. Keep model validation, retention, and routing explicit. Measure quality and alert latency before making claims about real workloads.
3. **Repair deployment.** Production Compose still fails fixed-name replicas validation and has missing build and config assets. Kubernetes ingress, TLS, network access, and persistent Redis topology need implementation and verification. Validate backup, restore, and failover on the selected target.

Keep the handoffs updated with the candidate state, commands, and observed outcomes for each checkpoint.
