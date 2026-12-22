import { createServer } from "node:http";
import { setTimeout as delay } from "node:timers/promises";
import express from "express";
import { WebSocket, WebSocketServer } from "ws";
import { createClient } from "redis";

const app = express();

// CORS middleware
app.use((req, res, next) => {
  res.header("Access-Control-Allow-Origin", "*");
  res.header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS");
  res.header(
    "Access-Control-Allow-Headers",
    "Origin, X-Requested-With, Content-Type, Accept, Authorization"
  );

  if (req.method === "OPTIONS") {
    res.sendStatus(200);
  } else {
    next();
  }
});
const wsPort = parseInt(process.env.WS_PORT || "8080", 10);

const server = createServer(app);
// Vercel imports the server and does the listening itself.
if (!process.env.VERCEL) {
  server.listen(wsPort, process.env.WS_HOST, () => {
    console.log(`dashboard-bff listening on ${wsPort}`);
  });
}
export default server;

// WebSocket server
const wss = new WebSocketServer({ server });

// Log WebSocket connections
wss.on("connection", (ws) => {
  ws.on("error", () => console.error("WebSocket error"));
  if (!alertReaderHealthy()) {
    ws.close(1013);
    return;
  }
  console.log(`WebSocket client connected. Total clients: ${wss.clients.size}`);

  ws.on("close", () => {
    console.log(
      `WebSocket client disconnected. Total clients: ${wss.clients.size}`
    );
  });
});

const alertStream = "anomaly-alerts";
const fingerprintStream = process.env.FINGERPRINT_STREAM || "system-fingerprints";
const detectorKey = fingerprintStream === "system-fingerprints"
  ? "anomaly-detector:v1:status"
  : `anomaly-detector:v1:${fingerprintStream}:status`;
const alertLimit = 100;
const readBlockMs = 1000;
const redisHost = process.env.REDIS_HOST || "redis-stack";
const redisPort = parseInt(process.env.REDIS_PORT || "6379", 10);
const redisClient = createClient({
  // A hosted Redis supplies REDIS_URL with its password, and rediss:// for TLS.
  url: process.env.REDIS_URL || `redis://${redisHost}:${redisPort}`,
  disableOfflineQueue: true,
});
const alertReader = redisClient.duplicate();
let lastAlertRead = -Infinity;
alertReader.on("error", () => {
  markAlertReaderUnavailable();
  console.error("Redis alert reader connection error");
});
redisClient.on("error", () => console.error("Redis read client error"));

function alertReaderHealthy() {
  return alertReader.isReady && performance.now() - lastAlertRead < 3 * readBlockMs;
}

function markAlertReaderUnavailable() {
  lastAlertRead = -Infinity;
  for (const client of wss.clients) {
    if (client.readyState === WebSocket.OPEN) client.close(1013);
  }
}

setInterval(() => {
  if (lastAlertRead !== -Infinity && !alertReaderHealthy()) markAlertReaderUnavailable();
}, readBlockMs).unref();

// A connection can die without either side being told. The dashboard reconnects when these stop.
setInterval(() => {
  for (const client of wss.clients) {
    if (client.readyState === WebSocket.OPEN) client.send('{"type":"heartbeat"}');
  }
}, Number(process.env.HEARTBEAT_MS) || 5_000).unref();

function normalizeAlert({ id, message: fields }) {
  const timestamp = new Date(Number(id.split("-")[0]));
  const { message, severity, kind, source, service, fingerprint_id } = fields;
  if (!message || !severity || Number.isNaN(timestamp.getTime())) return null;
  return {
    id,
    message,
    timestamp: timestamp.toISOString(),
    severity,
    ...((kind === "rule" || kind === "model") ? { kind } : {}),
    ...(source ? { source } : {}),
    ...(service?.trim() && /^[^\p{C}\p{Zl}\p{Zp}]{1,128}$/u.test(service) ? { service } : {}),
    ...(validStreamId(fingerprint_id) ? { fingerprint_id } : {}),
  };
}

async function readAlerts(after = "-") {
  // The inclusive range also accepts the highest possible stream ID.
  const entries = await redisClient.xRevRange(alertStream, "+", after, { COUNT: alertLimit + 1 });
  return entries
    .filter(({ id }) => id !== after)
    .slice(0, alertLimit)
    .map(normalizeAlert)
    .filter(Boolean);
}

async function followAlerts() {
  await alertReader.connect();
  let cursor = "0-0";
  let failed = false;
  while (true) {
    try {
      const streams = await alertReader.xRead(
        { key: alertStream, id: cursor },
        { BLOCK: readBlockMs, COUNT: alertLimit }
      );
      for (const entry of streams?.[0].messages ?? []) {
        const alert = normalizeAlert(entry);
        if (alert) {
          const payload = JSON.stringify({ ...alert, ts: alert.timestamp });
          for (const client of wss.clients) {
            if (client.readyState !== WebSocket.OPEN) continue;
            client.send(payload, (error) => {
              if (error) console.error("Failed to send alert", alert.id);
            });
          }
        }
        cursor = entry.id;
      }
      lastAlertRead = performance.now();
      failed = false;
    } catch {
      markAlertReaderUnavailable();
      if (!failed) console.error("Redis alert stream read failed");
      failed = true;
      await delay(250);
    }
  }
}

Promise.all([redisClient.connect(), followAlerts()]).catch(() => {
  console.error("Failed to initialize Redis");
  process.exit(1);
});

app.get("/health", async (_req, res) => {
  try {
    if (!redisClient.isReady || !alertReaderHealthy()) {
      throw new Error("Redis read client or alert reader unavailable");
    }
    const alerts = await readAlerts();
    if (!alertReaderHealthy()) throw new Error("Alert reader unavailable");
    res.json({
      status: "healthy",
      redis: "connected",
      alert_subscription: "subscribed",
      uptime: process.uptime(),
      timestamp: new Date().toISOString(),
      anomalies_count: alerts.length,
    });
  } catch {
    res.status(503).json({
      status: "unhealthy",
      redis: redisClient.isReady ? "connected" : "disconnected",
      alert_subscription: alertReaderHealthy() ? "subscribed" : "unavailable",
      error: "Redis read client or alert reader unavailable",
      timestamp: new Date().toISOString(),
    });
  }
});

// Root route for better user experience
app.get("/", (_req, res) => {
  res.json({
    service: "Dashboard BFF",
    status: "running",
    endpoints: {
      health: "/health",
      redisData: "/redis-data",
      fingerprints: "/api/fingerprints",
      anomalies: "/api/anomalies",
      websocket: "/ws",
    },
    description: "Backend service for AI Anomaly Detector Dashboard",
  });
});

const endpoints = [
  "GET:/api/data", "GET:/api/error", "GET:/api/users", "POST:/api/users",
  "GET:/api/orders", "GET:/api/admin", "GET:/api/gateway",
];
const statusCodes = Array.from({ length: 500 }, (_, index) => String(100 + index));

async function sketchCounts(key, values) {
  const counts = await redisClient.sendCommand(["CMS.QUERY", key, ...values]);
  const entries = values.map((value, index) => [value, counts[index]]);
  return Object.fromEntries(entries.filter(([, count]) => count > 0));
}

async function readDetectorStatus() {
  const unavailable = { state: "unavailable" };
  try {
    const status = JSON.parse(await redisClient.get(detectorKey));
    if (!status) return unavailable;
    const { cleanWindows, targetWindows, lastWindow } = status;
    if (!Number.isInteger(targetWindows) || targetWindows < 4 || targetWindows > 600
        || !Number.isInteger(cleanWindows) || cleanWindows < 0 || cleanWindows > targetWindows) {
      return unavailable;
    }
    if (lastWindow === null) return { state: "idle", cleanWindows, targetWindows, lastWindow };
    const { startMs, endMs } = lastWindow ?? {};
    const now = Date.now();
    if (!Number.isSafeInteger(startMs) || !Number.isSafeInteger(endMs)
        || startMs < 0 || endMs <= startMs || endMs > now) return unavailable;
    const stale = now - endMs > Math.max(30_000, 3 * (endMs - startMs));
    const state = stale ? "stale" : cleanWindows < targetWindows ? "warming_up" : "active";
    return { state, cleanWindows, targetWindows, lastWindow: { startMs, endMs } };
  } catch {
    return unavailable;
  }
}

app.get("/redis-data", async (_req, res) => {
  res.set("Cache-Control", "no-store");
  const detector = readDetectorStatus();
  try {
    const [endpointFrequency, statuses, fingerprints] = await Promise.all([
      sketchCounts("endpoint-frequency", endpoints),
      sketchCounts("status-codes", statusCodes),
      redisClient.xRevRange(fingerprintStream, "+", "-", { COUNT: 10 }),
    ]);
    let serviceCalls = null;
    try {
      const demoCall = "service-a:service-b";
      const exists = await redisClient.sendCommand(["CF.EXISTS", "service-calls", demoCall]);
      serviceCalls = exists ? [demoCall] : [];
    } catch {
      console.warn("Redis service topology unavailable");
    }
    const sourceHealth = fingerprintStream === "prometheus-system-fingerprints"
      ? (await redisClient.get("prometheus-source-health")) ?? "unavailable"
      : undefined;
    res.json({
      endpointFrequency,
      statusCodes: statuses,
      serviceCalls,
      sourceHealth,
      detector: await detector,
      systemFingerprints: fingerprints.map((item) => {
        const timestampRaw = Number(item.id.split("-")[0]);
        return {
          timestamp: new Date(timestampRaw).toISOString(),
          timestampRaw,
          streamId: item.id,
          data: item.message.data,
        };
      }),
    });
  } catch {
    res.status(503).json({ error: "Redis metrics are unavailable", detector: await detector });
  }
});

// API endpoint for fingerprints (expected by frontend)
app.get("/api/fingerprints", async (req, res) => {
  try {
    const systemFingerprints = [];
    const streamData = await redisClient.xRevRange(
      fingerprintStream,
      "+",
      "-",
      { COUNT: 100 }
    );
    systemFingerprints.push(
      ...streamData.flatMap((item) => {
        // Extract timestamp from Redis stream ID (format: timestamp-sequence)
        const rawTimestamp = parseInt(item.id.split("-")[0]);
        const readableTimestamp = new Date(rawTimestamp).toISOString();

        try {
          return [{
            timestamp: readableTimestamp,
            timestampRaw: rawTimestamp,
            streamId: item.id,
            fingerprint: JSON.parse(item.message.data),
          }];
        } catch {
          console.warn("Ignored malformed fingerprint", item.id);
          return [];
        }
      })
    );
    res.json(systemFingerprints);
  } catch (error) {
    console.error("Error fetching fingerprints:", error);
    res.status(500).json({ error: "Failed to fetch fingerprints" });
  }
});

// API endpoint for anomalies (expected by frontend)
app.get("/api/anomalies", async (req, res) => {
  res.set("Cache-Control", "no-store");
  const { after } = req.query;
  if (after !== undefined && !validStreamId(after)) {
    return res.status(400).json({ error: "Invalid alert cursor" });
  }
  try {
    res.json(await readAlerts(after));
  } catch {
    console.error("Error fetching anomalies");
    res.status(503).json({ error: "Alert history is unavailable" });
  }
});

function validStreamId(id) {
  return typeof id === "string"
    && /^(0|[1-9][0-9]{0,19})-(0|[1-9][0-9]{0,19})$/.test(id)
    && id.split("-").every((part) => BigInt(part) <= 18446744073709551615n);
}

// Vercel hands over a request as soon as this file has loaded, so connect first. If Redis is down,
// give up after 5 seconds and let the routes report it.
if (process.env.VERCEL) {
  for (let tries = 0; tries < 100 && !(redisClient.isReady && alertReaderHealthy()); tries += 1) {
    await delay(50);
  }
}
