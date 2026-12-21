import { dashboardEndpoints, mergeAlerts } from "./alert-feed";

function alert(id) {
  return { id, message: `Alert ${id}`, timestamp: new Date(id * 1000).toISOString() };
}

test("delayed history retains the live alert and displays the newest 25", () => {
  const history = Array.from({ length: 30 }, (_, index) => alert(index + 1));
  const merged = mergeAlerts([alert(31), alert(30)], history);

  expect(merged).toHaveLength(31);
  expect(merged.slice(0, 25).map(({ id }) => id)).toEqual(
    Array.from({ length: 25 }, (_, index) => 31 - index)
  );
});

test("the alert feed is bounded and skips malformed alerts", () => {
  const history = Array.from({ length: 110 }, (_, index) => alert(index));
  const merged = mergeAlerts([null, { ...alert(111), timestamp: "bad" }], history);

  expect(merged).toHaveLength(100);
  expect(merged[0].id).toBe(109);
  expect(merged[99].id).toBe(10);
});

test("history and WebSocket use the same backend for remote HTTP and same-origin HTTPS", () => {
  expect(dashboardEndpoints(new URL("http://dashboard.test:3001"))).toEqual({
    history: "http://dashboard.test:8080/api/anomalies",
    metrics: "http://dashboard.test:8080/redis-data",
    windows: "http://dashboard.test:8080/api/fingerprints",
    websocket: "ws://dashboard.test:8080/ws",
  });
  expect(dashboardEndpoints(new URL("https://dashboard.test"))).toEqual({
    history: "https://dashboard.test/api/anomalies",
    metrics: "https://dashboard.test/redis-data",
    windows: "https://dashboard.test/api/fingerprints",
    websocket: "wss://dashboard.test/ws",
  });
  expect(dashboardEndpoints(new URL("https://dashboard.test"), "https://bff.test").websocket)
    .toBe("wss://bff.test/ws");
});
