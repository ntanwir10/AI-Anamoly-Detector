import { setTimeout as delay } from "node:timers/promises";
import fetch from "node-fetch";
import { trafficGenerator } from "./traffic.js";

const collector = process.env.DATA_COLLECTOR_URL || "http://data-collector:4000";
const interval = Number(process.env.DEMO_INTERVAL_MS ?? 2000);
if (!Number.isInteger(interval) || interval < 1 || interval > 2147483647) {
  throw new Error("DEMO_INTERVAL_MS must be a positive timer interval");
}
const nextCall = trafficGenerator(process.env);

console.log(`service-a started with a ${interval} ms pause between requests`);
while (true) {
  const { endpoint, method, body } = nextCall();
  try {
    const response = await fetch(`${collector}/forward/service-b${endpoint}`, {
      method,
      headers: { "Content-Type": "application/json" },
      body,
      signal: AbortSignal.timeout(7000),
    });
    await response.text();
    console.log(`service-a → collector → service-b ${method} ${endpoint} => ${response.status}`);
  } catch (error) {
    console.error("service-a request failed:", error.message);
  }
  await delay(interval);
}
