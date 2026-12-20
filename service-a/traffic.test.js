import assert from "node:assert/strict";
import test from "node:test";
import { trafficGenerator } from "./traffic.js";

test("demo modes and error probability use the expected routes", () => {
  for (const env of [{ DEMO_MODE: "incident" }, { ERROR_ONLY: "1" }, { ERROR_PROB: "1" }]) {
    assert.deepEqual(trafficGenerator(env)(), { endpoint: "/api/error", method: "GET" });
  }
  assert.deepEqual(
    trafficGenerator({ DEMO_MODE: "baseline" })(),
    { endpoint: "/api/data", method: "GET" },
  );
  const zeroErrors = trafficGenerator({ DEMO_SEED: "1", ERROR_PROB: "0" });
  assert.ok(Array.from({ length: 100 }, zeroErrors).every(({ endpoint }) => endpoint !== "/api/error"));
});

test("seed reproduces mixed methods, endpoints, and payloads", () => {
  const env = { DEMO_SEED: "42", ERROR_PROB: "0.3" };
  const first = Array.from({ length: 100 }, trafficGenerator(env));
  assert.deepEqual(first, Array.from({ length: 100 }, trafficGenerator(env)));
  assert.ok(first.some(({ body }) => body));
  assert.ok(first.some(({ endpoint }) => endpoint === "/api/error"));
});
