import { activeIncidents, formatAgo, formatClock, formatDuration, groupIncidents, summarize } from "./incidents";
import { axisMax, breakdown, linePaths, toWindows } from "./traffic";

const T = Date.parse("2026-12-21T12:00:00Z");
const alert = (seconds, extra = {}) => ({
  id: `${T + seconds * 1000}-0`, timestamp: new Date(T + seconds * 1000).toISOString(),
  message: "Server errors", kind: "rule", source: "model", ...extra,
});
const newestFirst = (...alerts) => alerts.sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp));
const detector = (state, lastWindowSeconds, windowMs = 5000) => ({
  state, cleanWindows: 2, targetWindows: 4,
  lastWindow: { startMs: T + lastWindowSeconds * 1000 - windowMs, endMs: T + lastWindowSeconds * 1000 },
});
const live = { connected: true, historyStatus: "loaded", metricsStatus: "ok" };

test("one problem that repeats every window is one incident", () => {
  const [incident, ...rest] = groupIncidents(newestFirst(...[0, 5, 10, 15].map((at) => alert(at))));
  expect(rest).toEqual([]);
  expect(incident).toMatchObject({ count: 4, startMs: T, lastMs: T + 15_000, message: "Server errors" });
  expect(incident.startUnknown).toBeUndefined();
});

test("different causes, and the same cause much later, stay separate", () => {
  const incidents = groupIncidents(newestFirst(
    alert(0), alert(5), alert(200), alert(6, { service: "checkout" }), alert(7, { message: "Client errors" }),
  ));
  expect(incidents.map(({ message, service, count }) => [message, service, count])).toEqual([
    ["Server errors", undefined, 1], ["Client errors", undefined, 1],
    ["Server errors", "checkout", 1], ["Server errors", undefined, 2],
  ]);
});

test("an incident that alternates between two alerts is two incidents, not many", () => {
  const alerts = Array.from({ length: 20 }, (_, i) => alert(i * 5, { message: i % 2 ? "Many errors" : "Outage" }));
  expect(groupIncidents(newestFirst(...alerts)).map(({ count }) => count)).toEqual([10, 10]);
});

test("the start is unknown once older alerts have been dropped", () => {
  const alerts = Array.from({ length: 100 }, (_, i) => alert(i * 5));
  expect(groupIncidents(newestFirst(...alerts))[0].startUnknown).toBe(true);
  expect(groupIncidents([])).toEqual([]);
});

test("a problem is active until the server sees a run of clean windows", () => {
  const incidents = groupIncidents(newestFirst(alert(0), alert(5)));
  expect(activeIncidents(incidents, detector("active", 5))).toHaveLength(1);
  expect(activeIncidents(incidents, detector("active", 25))).toHaveLength(1);
  expect(activeIncidents(incidents, detector("active", 26))).toHaveLength(0);
  // Longer windows need longer to show that it is over.
  expect(activeIncidents(incidents, detector("active", 100, 30_000))).toHaveLength(1);
});

test("an unrelated event does not end a traffic problem", () => {
  const incidents = groupIncidents(newestFirst(alert(0), alert(600, { source: "log-rule", message: "Log error" })));
  const active = activeIncidents(incidents, detector("stale", 0), T + 3_600_000);
  expect(active.map(({ message }) => message)).toEqual(["Server errors"]);
});

test("a one-off event stops being active after a minute, even with no traffic windows", () => {
  const incidents = groupIncidents([alert(0, { source: "log-rule" })]);
  for (const state of [{ state: "idle", lastWindow: null }, detector("stale", -600), detector("active", 5), null]) {
    expect(activeIncidents(incidents, state, T + 59_000)).toHaveLength(1);
    expect(activeIncidents(incidents, state, T + 61_000)).toHaveLength(0);
  }
  // A traffic problem needs clean windows to end, not just time.
  expect(activeIncidents(groupIncidents([alert(0)]), detector("stale", 0), T + 3_600_000)).toHaveLength(1);
});

test("the headline says what matters most", () => {
  const incidents = groupIncidents(newestFirst(alert(0), alert(5)));
  const headline = (state) => summarize({ ...live, incidents: [], ...state });
  expect(headline({ incidents, detector: detector("active", 5) }))
    .toMatchObject({ tone: "critical", headline: "Server errors" });
  expect(headline({ incidents, detector: detector("active", 60) }))
    .toMatchObject({ tone: "ok", headline: "No problems detected" });
  expect(headline({ detector: detector("warming_up", 5) }).headline).toBe("Learning normal traffic (2 of 4)");
  expect(headline({ detector: { state: "idle", lastWindow: null } }).tone).toBe("neutral");
  expect(headline({ detector: detector("stale", 5) })).toMatchObject({ tone: "warning", headline: "No recent traffic" });
  expect(headline({ detector: { state: "unavailable" } }).headline).toBe("The detector is not running");
  expect(headline({ detector: undefined }).tone).toBe("warning");
});

test("an active problem says so when the page can no longer tell whether it is over", () => {
  const incidents = groupIncidents(newestFirst(alert(0), alert(5)));
  const detail = (state) => {
    const summary = summarize({ ...live, incidents, detector: detector("active", 5), ...state });
    expect(summary).toMatchObject({ tone: "critical", headline: "Server errors" });
    return summary.detail;
  };
  expect(detail({})).toBeNull();
  expect(detail({ detector: detector("stale", 5) })).toContain("Traffic has stopped");
  expect(detail({ detector: { state: "unavailable" } })).toContain("detector is not running");
  expect(detail({ connected: false })).toContain("out of date");
  expect(detail({ metricsStatus: "error", detector: null })).toContain("out of date");
});

test("it never says all is well when it cannot know", () => {
  const healthy = { ...live, incidents: [], detector: detector("active", 5) };
  expect(summarize(healthy).tone).toBe("ok");
  for (const blind of [
    { connected: false }, { historyStatus: "unavailable" }, { historyStatus: "loading" },
    { metricsStatus: "error" }, { metricsStatus: "loading" }, { connected: false, metricsStatus: "error" },
    { detector: null },
  ]) expect(summarize({ ...healthy, ...blind }).tone).not.toBe("ok");
});

test("times read naturally", () => {
  expect([0, 59_400, 60_000, 250_000, 3_600_000, 7_500_000, 90_000_000].map(formatDuration))
    .toEqual(["0s", "59s", "1m", "4m 10s", "1h", "2h 5m", "1d 1h"]);
  expect([-9000, 0, 12_000, 250_000, 7_500_000].map((ms) => formatAgo(T - ms, T)))
    .toEqual(["just now", "just now", "12s ago", "4m ago", "2h 5m ago"]);
  expect(formatClock(T - 172_800_000, T)).toMatch(/19/);
  expect(formatClock(T, T)).not.toMatch(/21/);
});

test("windows expose error shares and ignore malformed data", () => {
  const vector = Array(20).fill(0);
  vector[12] = 0.25; vector[15] = 0.5; vector[18] = 0.6; vector[19] = 8;
  const good = { fingerprint: vector, timestampRaw: T, streamId: "2-0" };
  const windows = toWindows([
    { ...good, timestampRaw: T + 5000, streamId: "3-0" }, good,
    { ...good, fingerprint: [1, 2] }, { ...good, timestampRaw: null }, { ...good, fingerprint: Array(20).fill("x") },
  ]);
  expect(windows.map(({ id }) => id)).toEqual(["2-0", "3-0"]);
  expect(windows[0]).toMatchObject({ clientErrors: 0.25, serverErrors: 1, rate: 8 });
  expect(toWindows(undefined)).toEqual([]);
});

test("a silent period breaks the line", () => {
  const windows = [0, 5, 10, 60, 65].map((at) => ({ at: at * 1000, rate: 5 }));
  const paths = linePaths(windows, "rate", 10, { width: 65, height: 10 });
  expect(paths).toEqual(["M0.0,5.0L5.0,5.0L10.0,5.0", "M60.0,5.0L65.0,5.0"]);
  expect(linePaths(windows.slice(0, 1), "rate", 10, { width: 65, height: 10 })).toEqual([]);
});

test("axes and breakdowns", () => {
  expect([0, 0.08, 0.3, 1].map((value) => axisMax(value, [0.1, 0.25, 0.5, 1]))).toEqual([0.1, 0.1, 0.5, 1]);
  expect(axisMax(730, [1, 5, 10, 50, 100, 500])).toBe(1000);
  expect(breakdown({ 200: 90, 500: 10 }, 100).map(({ label, share }) => [label, share])).toEqual([["200", 0.9], ["500", 0.1]]);
  expect(breakdown(undefined, 0)).toEqual([]);
});
