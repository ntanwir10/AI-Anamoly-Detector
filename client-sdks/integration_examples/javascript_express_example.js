#!/usr/bin/env node

const express = require("express");
const { AnomalyClient } = require("../javascript/anomaly-client");

const app = express();
const service = "express-demo-app";
const collectorUrl = process.env.ANOMALY_COLLECTOR_URL || process.env.ANOMALY_DETECTOR_URL;
const client = collectorUrl
  ? new AnomalyClient(collectorUrl, process.env.ANOMALY_API_KEY, { timeout: 5000, retries: 1 })
  : null;

app.get("/health", (req, res) => {
  res.json({ status: "healthy", service, telemetry: client ? "configured" : "disabled" });
});

if (client) {
  app.use((req, res, next) => {
    // Keep the SDK's source label independent of caller-supplied headers.
    req.headers["x-service-name"] = service;
    next();
  });
}

const track = client ? client.expressMiddleware(service) : (req, res, next) => next();

app.get("/api/products", track, (req, res) => {
  res.json({ products: [{ id: 1, name: "Sample product" }] });
});

app.get("/api/orders/:orderId", track, (req, res) => {
  res.json({ orders: [{ id: 1, status: "shipped" }] });
});

app.get("/api/timed-operation", track, async (req, res) => {
  if (req.query.outcome === "fail") {
    return res.status(500).json({ error: "Simulated processing error" });
  }
  if (req.query.outcome === "slow") {
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  res.json({ message: "Timed operation completed" });
});

const server = app.listen(Number(process.env.PORT || 3500), "127.0.0.1", () => {
  console.log(`Listening on http://127.0.0.1:${server.address().port}`);
});
