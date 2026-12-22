const START = Date.parse("2026-12-21T12:00:00Z");
const page = () => document.body.textContent;
const status = () => document.querySelector("[role='status']").textContent;
const causes = () => [...document.querySelectorAll("[data-incident] [data-cause]")].map((row) => row.textContent);

const makeAlert = (seconds, extra = {}) => ({
  id: `${START + seconds * 1000}-0`, message: `Alert ${seconds}`,
  timestamp: new Date(START + seconds * 1000).toISOString(), ...extra,
});

describe("dashboard", () => {
  const original = { fetch: global.fetch, WebSocket: global.WebSocket };
  let sockets;
  let finishHistory;
  let metrics;
  let metricsOk;
  let createRoot;
  let act;

  const advance = (ms) => act(async () => { jest.advanceTimersByTime(ms); });
  const sees = (seconds) => {
    metrics.detector.lastWindow = { startMs: START + seconds * 1000 - 5000, endMs: START + seconds * 1000 };
  };
  const beat = () => act(() => sockets[sockets.length - 1].onmessage({ data: '{"type":"heartbeat"}' }));
  const open = async () => {
    await act(async () => { require("./index"); });
    act(() => sockets[0].onopen());
  };
  const receive = (...alerts) => act(() => alerts.forEach((alert) => (
    sockets[sockets.length - 1].onmessage({ data: JSON.stringify(alert) }))));

  beforeEach(() => {
    sockets = [];
    finishHistory = [];
    metricsOk = true;
    metrics = {
      endpointFrequency: { "GET:/api/data": 60 }, statusCodes: { 200: 90, 504: 10 },
      serviceCalls: ["service-a:service-b"],
      detector: { state: "active", cleanWindows: 4, targetWindows: 4 },
    };
    sees(0);
    jest.useFakeTimers();
    jest.setSystemTime(START);
    document.body.innerHTML = '<div id="root"></div>';
    global.IS_REACT_ACT_ENVIRONMENT = true;
    jest.resetModules();
    ({ act } = require("react"));
    createRoot = jest.spyOn(require("react-dom/client"), "createRoot");
    global.WebSocket = jest.fn(() => {
      const socket = { close: jest.fn() };
      sockets.push(socket);
      return socket;
    });
    const vector = Array(20).fill(0);
    vector[7] = 0.6; vector[15] = 0.4; vector[19] = 8;
    global.fetch = jest.fn((url) => {
      const { pathname } = new URL(url);
      if (pathname === "/api/anomalies") return new Promise((resolve) => finishHistory.push(resolve));
      const windows = [0, 5].map((at) => ({ streamId: `${at}-0`, timestampRaw: START + at * 1000, fingerprint: vector }));
      return Promise.resolve(pathname === "/redis-data"
        ? { ok: metricsOk, json: async () => metrics } : { ok: metricsOk, json: async () => windows });
    });
  });

  afterEach(() => {
    act(() => createRoot.mock.results[0].value.unmount());
    document.body.innerHTML = "";
    Object.assign(global, original);
    delete global.IS_REACT_ACT_ENVIRONMENT;
    jest.useRealTimers();
  });

  const loadHistory = (alerts, request = finishHistory.length - 1) =>
    act(async () => finishHistory[request]({ ok: true, json: async () => alerts }));

  test("keeps live alerts that arrive while history loads, and resumes after a reconnect", async () => {
    await open();
    receive(makeAlert(30), makeAlert(31, { kind: "rule", source: "log-rule", service: "checkout" }));
    expect(page()).toContain("Service checkout");
    expect(page()).toContain("Reported by application logs");

    await loadHistory(Array.from({ length: 30 }, (_, index) => makeAlert(index + 1)));
    expect(causes()).toEqual(Array.from({ length: 31 }, (_, index) => `Alert ${31 - index}`));

    act(() => {
      sockets[0].onclose();
      jest.advanceTimersByTime(1000);
      sockets[1].onopen();
      sockets[1].onmessage({ data: JSON.stringify(makeAlert(34)) });
      sockets[1].onclose();
      jest.advanceTimersByTime(1000);
      sockets[2].onopen();
    });
    const resumed = global.fetch.mock.calls.filter(([url]) => url.includes("?after="));
    expect(resumed.map(([url]) => new URL(url).searchParams.get("after")))
      .toEqual([makeAlert(31).id, makeAlert(31).id]);
    expect(resumed[0][1].signal.aborted).toBe(true);

    await loadHistory([makeAlert(34), makeAlert(33), makeAlert(32)]);
    expect(causes().slice(0, 4)).toEqual(["Alert 34", "Alert 33", "Alert 32", "Alert 31"]);
  });

  test("replaces a connection that goes silent, and loads what it missed", async () => {
    await open();
    await loadHistory([]);
    for (let count = 0; count < 4; count += 1) {
      await advance(10_000);
      beat();
    }
    expect(sockets).toHaveLength(1);

    // The connection dies during an outage, without a close event. That must not look like a recovery.
    const outage = { message: "Outage", source: "model" };
    receive(makeAlert(40, outage));
    for (const at of [45, 50, 55]) {
      sees(at);
      await advance(5000);
      expect(status()).toBe("Outage");
    }
    expect(sockets[0].close).toHaveBeenCalled();
    expect(page()).toContain("Can't reach the server, so this may be out of date.");
    await advance(1000);
    expect(sockets).toHaveLength(2);
    act(() => sockets[1].onopen());
    await loadHistory([45, 50, 55].map((at) => makeAlert(at, outage)));
    expect(status()).toBe("Outage");
    expect(page()).toContain("For 15s, 4 alerts");
  });

  test("a repeating outage is one incident that visibly starts, ages and ends", async () => {
    await open();
    await loadHistory([]);
    expect(status()).toBe("No problems detected");

    const outage = { message: "Server errors: at least half of requests are failing.", kind: "rule", source: "model" };
    for (let at = 5; at <= 40; at += 5) {
      await advance(5000);
      sees(at);
      receive(makeAlert(at, outage));
    }
    expect(causes()).toEqual([outage.message]);
    expect(page()).toContain("For 35s, 8 alerts");
    expect(status()).toBe(outage.message);
    expect(document.title).toBe(`(!) ${outage.message} | Anomaly detection`);

    // The age keeps counting although no alert arrives.
    await advance(4000);
    expect(page()).toContain("last seen just now");
    await advance(3000);
    expect(page()).toContain("last seen 7s ago");

    sees(65);
    beat();
    await advance(9000);
    beat();
    await advance(9000);
    expect(status()).toBe("No problems detected");
    expect(page()).toContain("Last problem ended 25s ago.");
    expect(document.querySelector("[data-incident]").textContent).toContain("Ended");
    expect(document.title).not.toContain("(!)");
  });

  test("announces the headline and its note, not every alert or every tick", async () => {
    await open();
    const announced = () => [...document.querySelectorAll("[role='status']")].map((region) => region.textContent);
    // The note's region is there before it has anything to say.
    expect(announced()).toEqual(["Loading…", ""]);
    receive(...[1, 2, 3].map((at) => makeAlert(at)));
    expect(document.querySelectorAll("[role='alert'], [aria-live]")).toHaveLength(0);
    expect(announced()).toEqual(["Alert 3", "2 other problems are also active."]);
    await advance(8000);
    expect(page()).toContain("last seen 5s ago");
    expect(announced()).toEqual(["Alert 3", "2 other problems are also active."]);

    // Losing the server mid-incident leaves the headline alone, so the note must carry it.
    act(() => sockets[0].onclose());
    expect(announced()).toEqual(["Alert 3", "Can't reach the server, so this may be out of date. Reconnecting…"]);
  });

  test("says so when it is blind instead of looking healthy", async () => {
    await open();
    await loadHistory([]);
    metricsOk = false;
    await advance(5000);
    expect(status()).toBe("Metrics unavailable");
    act(() => sockets[0].onclose());
    expect(status()).toBe("Can't reach the server");
    metricsOk = true;
    metrics.detector.state = "stale";
    await advance(5000);
    act(() => sockets[sockets.length - 1].onopen());
    await loadHistory([]);
    expect(status()).toBe("No recent traffic");
  });

  test("losing metrics or the detector does not revive an outage that ended", async () => {
    await open();
    sees(3600);
    await advance(5000);
    await loadHistory([makeAlert(5, { source: "model", message: "Outage" })]);
    expect(status()).toBe("No problems detected");
    metrics.detector = { state: "unavailable" };
    await advance(5000);
    expect(status()).toBe("The detector is not running");
    beat();
    metricsOk = false;
    delete metrics.detector;
    await advance(5000);
    expect(status()).toBe("Metrics unavailable");
    expect(document.querySelector("[data-incident]").textContent).toContain("Ended");
  });

  test("does not say all is well until missed alerts have loaded after a reconnect", async () => {
    await open();
    await loadHistory([]);
    expect(status()).toBe("No problems detected");
    act(() => {
      sockets[0].onclose();
      jest.advanceTimersByTime(1000);
      sockets[1].onopen();
    });
    expect(status()).toBe("Loading…");
    await loadHistory([makeAlert(3, { source: "model", message: "Missed outage" })]);
    expect(status()).toBe("Missed outage");
  });

  test("shows recent windows, real route names and what is failing", async () => {
    await open();
    await loadHistory([]);
    expect(page()).toContain("Server errors40%");
    expect(page()).toContain("Requests per second8");
    expect(document.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(page()).toContain("GET /api/data");
    expect(page()).toContain("Other routes40 40%");
    expect(page()).toContain("504server error10 10%");
    expect(page()).toContain("Calls seen: service-a → service-b");
  });

  test("dismissing hides what has ended but never an ongoing outage", async () => {
    const dismiss = () => [...document.querySelectorAll("button")].find((b) => b.textContent.includes("Dismiss"));
    await open();
    await loadHistory([makeAlert(5, { source: "model", message: "Outage" }), makeAlert(-300)]);
    expect(causes()).toEqual(["Outage", "Alert -300"]);
    dismiss().focus();
    act(() => dismiss().click());
    expect(causes()).toEqual(["Outage"]);
    expect(status()).toBe("Outage");
    expect(dismiss()).toBeUndefined();
    // The button is gone, so keyboard focus moves to the list instead of the top of the page.
    expect(document.activeElement.textContent).toBe("Incidents");

    sees(60);
    await advance(5000);
    act(() => dismiss().click());
    expect(causes()).toEqual([]);
    expect(page()).toContain("No incidents");
    receive(makeAlert(90));
    expect(causes()).toEqual(["Alert 90"]);
  });
});
