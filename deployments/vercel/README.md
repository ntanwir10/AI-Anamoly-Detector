# Vercel demo

`vercel.json` in the repository root deploys three parts to one project:

| Part | Runs as | Contents |
| --- | --- | --- |
| `pipeline` | Daemon | service-a, service-b, data-collector, aggregator, and ai-service in one container |
| `backend` | Service | dashboard-bff, read-only |
| `dashboard` | Service | dashboard-ui, static |

Vercel Daemons and Services are both in beta. Daemons run for production deployments only.

## Deploy

1. Run `vercel link` in the repository root.
2. Add **Redis** (Redis Cloud) to the project from the Vercel Marketplace, with no custom prefix so that the variable is named `REDIS_URL`. Upstash does not offer the Count-Min Sketch and Cuckoo filter commands used here.
3. Run `vercel deploy --prod`.

## Limits

- The dashboard is public and has no login. Use it for simulated data only. For real data, use the [single-host HTTPS deployment](../README.md).
- The free Redis Cloud plan has no TLS, so the password and data cross the network unencrypted. Paid plans support it: use a `rediss://` URL.
- On the Hobby plan, Daemons stop when the monthly quota runs out and start again on the first of the next month.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `REDIS_URL` | none, required | Redis connection, including the password |
| `BASELINE_SECONDS` | `540` | Length of each normal period |
| `INCIDENT_SECONDS` | `60` | Length of each simulated outage |

To stop the pipeline, run `vercel daemons scale pipeline iad1=0`. To start it again, run `vercel daemons scale pipeline --reset`.
