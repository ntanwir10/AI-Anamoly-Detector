import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { on, once } from "node:events";
import { createServer } from "node:net";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createClient } from "redis";
import { WebSocket } from "ws";

const host = "127.0.0.1";
const entry = fileURLToPath(new URL("../index.js", import.meta.url));
const alertStream = "anomaly-alerts";
const retained = { TRIM: { strategy: "MAXLEN", strategyModifier: "=", threshold: 100 } };

async function availablePort() {
  const reservation = createServer().listen(0, host);
  await once(reservation, "listening");
  const { port } = reservation.address();
  await new Promise((resolve) => reservation.close(resolve));
  return port;
}

function start(t, command, args, env = process.env) {
  const child = spawn(command, args, { env, stdio: ["ignore", "pipe", "pipe"] });
  let output = "";
  for (const stream of [child.stdout, child.stderr]) {
    stream.on("data", (chunk) => { output += chunk.toString(); });
  }
  const exited = once(child, "close");
  // Surface startup failures through the fixture assertions and cleanup.
  exited.catch(() => {});
  t.after(async () => {
    child.kill();
    await exited;
  });
  return { child, exited, output: () => output };
}

async function eventually(check, failure) {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (await check()) return;
    await delay(50);
  }
  assert.fail(failure());
}

test("Redis alert delivery replays retained history and recovers readiness", { timeout: 20000 }, async (t) => {
  const redisPort = await availablePort();
  const startRedis = () => start(t, "redis-server", [
    "--bind", host, "--port", String(redisPort), "--save", "", "--appendonly", "no",
  ]);
  const redis = startRedis();
  await eventually(() => /Ready to accept connections/i.test(redis.output()), redis.output);

  const publisher = createClient({ socket: { host, port: redisPort, reconnectStrategy: false } });
  publisher.on("error", () => {});
  await publisher.connect();
  t.after(async () => { if (publisher.isOpen) await publisher.disconnect(); });

  const startBff = (port) => start(t, process.execPath, [entry], {
    ...process.env, REDIS_HOST: host, REDIS_PORT: String(redisPort), WS_HOST: host, WS_PORT: String(port),
    FINGERPRINT_STREAM: "system-fingerprints", HEARTBEAT_MS: "500",
  });
  const port = await availablePort();
  const bff = startBff(port);
  const request = (path) => fetch(`http://${host}:${port}${path}`, { signal: AbortSignal.timeout(1000) });
  const healthStatus = async () => (await request("/health").catch(() => null))?.status;
  const history = async (after) => {
    const response = await request(`/api/anomalies${after === undefined ? "" : `?after=${after}`}`);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get("cache-control"), "no-store");
    return response.json();
  };
  const openSocket = async () => {
    const socket = new WebSocket(`ws://${host}:${port}/ws`);
    t.after(() => socket.terminate());
    await once(socket, "open");
    return socket;
  };
  await eventually(async () => (await healthStatus()) === 200, bff.output);
  assert.deepEqual(await history(), []);

  const detectorKey = "anomaly-detector:v1:status";
  const detector = async () => {
    const response = await request("/redis-data");
    // The fixture has plain Redis, so CMS metrics fail independently of detector status.
    assert.equal(response.status, 503);
    assert.equal(response.headers.get("cache-control"), "no-store");
    return (await response.json()).detector;
  };
  assert.deepEqual(await detector(), { state: "unavailable" });
  const now = Date.now();
  const recent = { startMs: now - 5000, endMs: now };
  for (const [state, cleanWindows, lastWindow] of [
    ["idle", 0, null],
    ["warming_up", 2, recent],
    ["active", 4, recent],
    ["stale", 4, { startMs: now - 40_000, endMs: now - 35_000 }],
  ]) {
    const status = { cleanWindows, targetWindows: 4, lastWindow };
    await publisher.set(detectorKey, JSON.stringify(status), { EX: 30 });
    assert.deepEqual(await detector(), { state, ...status });
  }
  await publisher.pExpire(detectorKey, 1);
  await eventually(async () => (await detector()).state === "unavailable", bff.output);
  assert.equal(await healthStatus(), 200);

  const socket = await openSocket();
  const live = (async () => {
    for await (const [data] of on(socket, "message")) {
      if (JSON.parse(data).type !== "heartbeat") return [data];
    }
  })();
  const message = "test-only-payload-redaction-marker";
  const provenance = { kind: "rule", source: "model", fingerprint_id: "55-0" };
  const alertId = await publisher.xAdd(alertStream, "1-0", { message, severity: "high", ...provenance }, retained);
  const [frame] = await live;
  const alert = { id: alertId, message, severity: "high", ...provenance, timestamp: "1970-01-01T00:00:00.001Z" };
  assert.deepEqual(JSON.parse(frame), { ...alert, ts: alert.timestamp });
  assert.deepEqual(await history(), [alert]);
  assert.deepEqual(await history(alertId), []);
  assert.deepEqual(await history("18446744073709551615-18446744073709551615"), []);
  for (const invalid of ["", "1", "1-0&after=2-0", "18446744073709551616-0", "%2B", "1-0%0A"]) {
    const response = await request(`/api/anomalies?after=${invalid}`);
    assert.equal(response.status, 400, invalid);
    assert.equal(response.headers.get("cache-control"), "no-store");
  }
  assert.ok(!bff.output().includes(message));
  const [heartbeat] = await once(socket, "message", { signal: AbortSignal.timeout(2000) });
  assert.deepEqual(JSON.parse(heartbeat), { type: "heartbeat" });

  // Vercel imports the server and can hand it a request at once.
  const importedPort = await availablePort();
  const imported = start(t, process.execPath, ["--input-type=module", "-e", `
    const { default: server } = await import(${JSON.stringify(pathToFileURL(entry).href)});
    server.listen(${importedPort}, "${host}", async () => {
      const { status } = await fetch("http://${host}:${importedPort}/health");
      console.log("first request " + status);
    });
  `], { ...process.env, VERCEL: "1", REDIS_URL: `redis://${host}:${redisPort}` });
  await eventually(() => /first request \d/.test(imported.output()), imported.output);
  assert.match(imported.output(), /first request 200/);

  const fingerprints = publisher.multi();
  for (let n = 1; n <= 104; n += 1) {
    fingerprints.xAdd("system-fingerprints", `${n}-0`, { data: `[${n}]` });
  }
  fingerprints.xAdd("system-fingerprints", "105-0", { data: "malformed" });
  await fingerprints.exec();
  const latest = await (await request("/api/fingerprints")).json();
  assert.equal(latest[0].streamId, "104-0");
  assert.equal(latest.at(-1).streamId, "6-0");

  bff.child.kill();
  await bff.exited;
  await publisher.xAdd(alertStream, "1-1", { message: "During BFF downtime", severity: "medium" }, retained);
  const restartedBff = startBff(port);
  await eventually(async () => (await healthStatus()) === 200, restartedBff.output);
  const offlineAlert = { id: "1-1", message: "During BFF downtime", severity: "medium", timestamp: alert.timestamp };
  assert.deepEqual(await history(), [offlineAlert, alert]);
  assert.deepEqual(await history(alertId), [offlineAlert]);

  const overflow = publisher.multi();
  for (let sequence = 2; sequence <= 102; sequence += 1) {
    overflow.xAdd(alertStream, `1-${sequence}`, { message: "Retained alert", severity: "high" }, retained);
  }
  await overflow.exec();
  const retainedAlerts = await history(alertId);
  assert.equal(retainedAlerts.length, 100);
  assert.equal(retainedAlerts[0].id, "1-102");
  assert.equal(retainedAlerts.at(-1).id, "1-3");
  assert.deepEqual(await history("1-101"), retainedAlerts.slice(0, 1));
  assert.equal((await (await request("/health")).json()).anomalies_count, 100);

  const degradedSocket = await openSocket();
  const closed = once(degradedSocket, "close");
  await publisher.sendCommand(["ACL", "SETUSER", "default", "-xread"]);
  assert.equal(await publisher.ping(), "PONG");
  await eventually(async () => (await healthStatus()) === 503, restartedBff.output);
  assert.equal((await closed)[0], 1013);
  const refusedSocket = await openSocket();
  assert.equal((await once(refusedSocket, "close"))[0], 1013);
  const missedId = await publisher.xAdd(alertStream, "*", { message: "Replay after reader error", severity: "high" }, retained);
  assert.equal((await history("1-102"))[0].id, missedId);
  await publisher.sendCommand(["ACL", "SETUSER", "default", "+xread"]);
  await eventually(async () => (await healthStatus()) === 200, restartedBff.output);

  await publisher.sendCommand(["ACL", "SETUSER", "default", "-xrevrange"]);
  assert.equal(await healthStatus(), 503);
  assert.equal((await request("/api/anomalies")).status, 503);
  await publisher.sendCommand(["ACL", "SETUSER", "default", "+xrevrange"]);
  assert.equal(await healthStatus(), 200);

  const stalledSocket = await openSocket();
  const stalled = once(stalledSocket, "close", { signal: AbortSignal.timeout(6000) });
  redis.child.kill("SIGSTOP");
  try {
    assert.equal((await stalled)[0], 1013);
    assert.equal(await healthStatus(), 503);
  } finally {
    redis.child.kill("SIGCONT");
  }
  await eventually(async () => (await healthStatus()) === 200, restartedBff.output);

  redis.child.kill();
  await redis.exited;
  await eventually(async () => (await healthStatus()) === 503, restartedBff.output);
  const restartedRedis = startRedis();
  await eventually(() => /Ready to accept connections/i.test(restartedRedis.output()), restartedRedis.output);
  await publisher.connect();
  await eventually(async () => (await healthStatus()) === 200, restartedBff.output);
  const recoveredSocket = await openSocket();
  const recovered = once(recoveredSocket, "message");
  const knownService = { kind: "rule", source: "log-rule", service: "checkout" };
  const recoveredId = await publisher.xAdd(alertStream, "*", { message, severity: "low", ...knownService }, retained);
  const liveRecovered = JSON.parse((await recovered)[0]);
  const historyRecovered = (await history())[0];
  assert.equal(historyRecovered.id, recoveredId);
  assert.equal(historyRecovered.service, "checkout");
  assert.deepEqual(liveRecovered, { ...historyRecovered, ts: historyRecovered.timestamp });
  assert.ok(!restartedBff.output().includes(message));
});
