import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import https from "node:https";
import { resolve, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const cwd = resolve(process.argv[2] ?? ".");
const project = process.env.ANOMALY_QUALIFICATION_PROJECT || "anomaly-plan-qa";
const fixture = join(cwd, "fixture");
const sourceFiles = [
  "deployments/docker-compose.production.yml",
  "deployments/docker-compose.prometheus.yml",
  "deployments/qualification/compose.yml",
];
const origin = "https://127.0.0.1:18443";
const ca = readFileSync(join(fixture, "fullchain.pem"));
const basic = "Basic " + Buffer.from("qa:" + readFileSync(join(fixture, "password"), "utf8")).toString("base64");
const bearer = "Bearer " + readFileSync(join(fixture, "sdk-api-key"), "utf8").trim();

function compose(args, files = sourceFiles) {
  return execFileSync("docker", [
    "compose", "-p", project, "--env-file", "fixture.env",
    ...files.flatMap((file) => ["-f", file]), ...args,
  ], { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], timeout: 60000 }).trim();
}

function redis(service, ...args) {
  return compose(["exec", "-T", service, "redis-cli", "--raw", ...args]);
}

function request(route, { auth = basic, method = "GET", payload, id } = {}) {
  const headers = { Authorization: auth, Connection: "close" };
  const data = payload === undefined ? undefined : JSON.stringify(payload);
  if (data) {
    headers["Content-Type"] = "application/json";
    headers["Content-Length"] = Buffer.byteLength(data);
  }
  if (id) headers["Idempotency-Key"] = id;
  return new Promise((done, fail) => {
    const request = https.request(origin + route, { ca, method, headers }, (response) => {
      let body = "";
      response.setEncoding("utf8");
      response.on("data", (chunk) => { body += chunk; });
      response.on("end", () => done({ status: response.statusCode, body }));
      response.on("error", fail);
    });
    request.setTimeout(5000, () => request.destroy(new Error("HTTPS request timed out")));
    request.on("error", fail);
    request.end(data);
  });
}

async function json(route) {
  const result = await request(route);
  assert.equal(result.status, 200, route);
  return JSON.parse(result.body);
}

async function until(label, check, limit = 40000) {
  const deadline = Date.now() + limit;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const result = await check();
      if (result) return result;
    } catch (error) { lastError = error; }
    await delay(500);
  }
  assert.fail(lastError ? label + ": " + lastError.message : label);
}

function mode(value) {
  writeFileSync(join(fixture, "mode"), value + "\n");
}

async function phase(value) {
  mode(value);
  const start = Date.now();
  await delay(10500);
  return { start: start + 2500, end: Date.now() };
}

function fingerprintRows() {
  const output = compose(["exec", "-T", "redis-stack", "redis-cli", "--json",
    "XRANGE", "prometheus-system-fingerprints", "-", "+"]);
  return JSON.parse(output).map(([id, flat]) => ({
    id,
    start: Number(flat[flat.indexOf("window_start_ms") + 1]),
    end: Number(flat[flat.indexOf("window_end_ms") + 1]),
  }));
}

function percentile(samples, fraction) {
  if (!samples.length) return null;
  return Math.round([...samples].sort((a, b) => a - b)[Math.ceil(samples.length * fraction) - 1]);
}

async function verifyDetector() {
  mode("idle");
  await until("idle collector and detector were not reported", async () => {
    const metrics = await json("/redis-data");
    return metrics.sourceHealth === "idle" && metrics.detector.state === "idle";
  });
  mode("baseline");
  await until("detector did not finish warm-up from authenticated Prometheus", async () =>
    (await json("/redis-data")).detector.state === "active");
  const baseline = await phase("baseline");
  const incident = await phase("incident");
  mode("idle");

  const alerts = await json("/api/anomalies");
  const predicted = new Map(alerts
    .filter((alert) => alert.source === "model" && alert.fingerprint_id)
    .map((alert) => [alert.fingerprint_id, Date.parse(alert.timestamp)]));
  const rows = fingerprintRows();
  const labelled = (label) => rows.filter((row) => row.start >= label.start && row.end <= label.end);
  const clean = labelled(baseline);
  const failures = labelled(incident);
  assert.ok(clean.length >= 3 && failures.length >= 3, "too few labelled windows");
  const tp = failures.filter((row) => predicted.has(row.id)).length;
  const fp = clean.filter((row) => predicted.has(row.id)).length;
  const fn = failures.length - tp;
  const tn = clean.length - fp;
  assert.ok(tp > 0, "no labelled incident window produced an alert");
  const latency = failures.filter((row) => predicted.has(row.id)).map((row) => predicted.get(row.id) - row.end);
  console.log("Detector fixture results", JSON.stringify({
    tp, fp, fn, tn, precision: tp / (tp + fp), recall: tp / failures.length,
    p95WindowEndToAlertMs: percentile(latency, 0.95),
  }));
  const fingerprints = await json("/api/fingerprints");
  assert.ok(fingerprints.every(({ fingerprint }) => fingerprint.length === 20 && fingerprint.every(Number.isFinite)));
  console.log("Authenticated Prometheus, finite windows, and detector idle and active states passed");
}

async function verifyProviderOutage() {
  compose(["stop", "-t", "2", "prometheus"]);
  await until("provider outage was not exposed through the dashboard API", async () =>
    (await json("/redis-data")).sourceHealth === "provider_error");
  const last = (await json("/api/fingerprints"))[0].streamId;
  await delay(1500);
  assert.equal((await json("/api/fingerprints"))[0].streamId, last);
  compose(["up", "-d", "--no-deps", "prometheus"]);
  await until("Prometheus collector did not recover", async () =>
    (await json("/redis-data")).sourceHealth === "idle");
  console.log("Real Prometheus outage and recovery produced no fabricated windows");
}

async function verifyLoad() {
  const before = Number(redis("redis-stack", "XLEN", "detailed-metrics"));
  const writes = [];
  for (let index = 0; index < 300; index += 1) {
    const started = performance.now();
    writes.push(request("/api/metrics", {
      auth: bearer, method: "POST", id: randomUUID(),
      payload: { service: "qualification", endpoint: "GET:/api/data", metrics: { status_code: 200, response_time: 15 } },
    }).then(({ status }) => ({ status, ms: performance.now() - started })));
    await delay(50);
  }
  const completed = await Promise.all(writes);
  assert.ok(completed.every(({ status }) => status === 200), "one or more writes failed below the ingress limit");
  assert.equal(Number(redis("redis-stack", "XLEN", "detailed-metrics")) - before, writes.length);
  console.log("HTTPS ingest load", JSON.stringify({
    requests: completed.length, offeredPerSecond: 20,
    failures: 0, p50Ms: percentile(completed.map(({ ms }) => ms), 0.50),
    p95Ms: percentile(completed.map(({ ms }) => ms), 0.95),
  }));
  await until("detector did not expose stale input", async () => (await json("/redis-data")).detector.state === "stale");
}

async function verifyFailover() {
  const ingest = {
    auth: bearer, method: "POST", id: randomUUID(),
    payload: { service: "qualification", endpoint: "GET:/api/data", metrics: { status_code: 200, response_time: 15 } },
  };
  const before = Number(redis("redis-stack", "XLEN", "detailed-metrics"));
  const [accepted, duplicate] = await Promise.all([
    request("/api/metrics", ingest),
    request("/api/metrics", ingest),
  ]);
  assert.equal(accepted.status, 200);
  assert.deepEqual(duplicate, accepted);
  const conflict = await request("/api/metrics", {
    ...ingest, payload: { ...ingest.payload, endpoint: "GET:/api/error" },
  });
  assert.equal(conflict.status, 409);
  assert.equal(Number(redis("redis-stack", "XLEN", "detailed-metrics")), before + 1);

  const alertId = redis("redis-stack", "XADD", "anomaly-alerts", "MAXLEN", "=", "100", "*",
    "message", "Redis recovery drill", "severity", "high", "source", "qualification");
  await until("replica did not receive the recovery alert", () =>
    redis("redis-recovery", "XRANGE", "anomaly-alerts", alertId, alertId).startsWith(alertId));
  const started = Date.now();
  compose(["stop", "-t", "2", "redis-stack"]);
  await until("history remained apparently healthy after stopping Redis", async () =>
    (await request("/api/anomalies")).status === 503);
  assert.equal(redis("redis-recovery", "REPLICAOF", "NO", "ONE"), "OK");
  compose(["up", "-d", "--no-deps", "--wait", "--wait-timeout", "45",
    "data-collector", "dashboard-bff", "ai-service", "prometheus-pilot"],
  [...sourceFiles, "deployments/qualification/promoted.yml"]);
  await until("history did not recover the original ID after promotion", async () =>
    (await json("/api/anomalies")).some(({ id }) => id === alertId));
  assert.deepEqual(await request("/api/metrics", ingest), accepted);
  assert.equal(Number(redis("redis-recovery", "XLEN", "detailed-metrics")), before + 1);
  assert.equal((await request("/api/metrics", { ...ingest, id: randomUUID() })).status, 200);
  assert.equal(Number(redis("redis-recovery", "XLEN", "detailed-metrics")), before + 2);
  const resumeMs = Date.now() - started;
  assert.ok(resumeMs <= 60_000, "disposable Redis recovery exceeded 60 seconds");
  console.log("Redis manual promotion", JSON.stringify({
    verifiedAlertSurvived: true, verifiedKeyedReplay: true, resumeMs,
  }));
}

try {
  if (!process.argv.includes("--failover-only")) {
    await verifyDetector();
    await verifyProviderOutage();
    await verifyLoad();
  }
  await verifyFailover();
} catch (error) {
  mode("idle");
  console.error(error.stderr?.toString() || error);
  process.exitCode = 1;
}
