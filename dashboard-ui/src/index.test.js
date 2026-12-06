import { act } from "react";

test("the rendered alert list preserves live updates during history loading", async () => {
  const originalFetch = global.fetch;
  const originalWebSocket = global.WebSocket;
  const sockets = [];
  const finishHistory = [];
  const createRoot = jest.spyOn(require("react-dom/client"), "createRoot");
  const metrics = {
    endpointFrequency: {}, statusCodes: {}, serviceCalls: [], systemFingerprints: [],
    detector: { state: "warming_up", cleanWindows: 2, targetWindows: 4 },
  };
  let metricsOk = true;
  jest.useFakeTimers();
  document.body.innerHTML = '<div id="root"></div>';
  global.IS_REACT_ACT_ENVIRONMENT = true;
  global.WebSocket = jest.fn(() => {
    const socket = { close: jest.fn() };
    sockets.push(socket);
    return socket;
  });
  global.fetch = jest.fn((url) => new URL(url).pathname === "/api/anomalies"
    ? new Promise((resolve) => finishHistory.push(resolve))
    : Promise.resolve({ ok: metricsOk, json: async () => metrics }));

  const makeAlert = (id) => ({
    id: `${id * 1000}-0`, message: `Alert ${id}`, timestamp: new Date(id * 1000).toISOString(),
  });

  try {
    await act(async () => { require("./index"); });
    expect(document.body.textContent).toContain("Detector: Warming up (2/4 clean windows)");
    expect(global.fetch).not.toHaveBeenCalledWith(expect.stringContaining("/api/anomalies"), expect.anything());
    act(() => sockets[0].onopen());
    expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining("/api/anomalies"), expect.anything());

    act(() => {
      sockets[0].onmessage({ data: JSON.stringify(makeAlert(30)) });
      sockets[0].onmessage({ data: JSON.stringify({
        ...makeAlert(31), kind: "rule", source: "log-rule", service: "checkout",
      }) });
    });
    expect(document.body.textContent).toContain("Alert 31");
    expect(document.body.textContent).toContain("Rule alert · Source: log-rule · Service: checkout");

    const history = Array.from({ length: 30 }, (_, index) => makeAlert(index + 1));
    await act(async () => finishHistory[0]({ ok: true, json: async () => history }));

    const rows = [...document.querySelectorAll(".alert-critical[role='alert']")];
    expect(rows.map((row) => row.lastElementChild.textContent)).toEqual(
      Array.from({ length: 25 }, (_, index) => `Alert ${31 - index}`)
    );
    expect(document.body.textContent).toContain("Showing 25 of 31");

    act(() => {
      sockets[0].onclose();
      jest.advanceTimersByTime(1000);
      sockets[1].onopen();
      sockets[1].onmessage({ data: JSON.stringify(makeAlert(34)) });
      sockets[1].onclose();
      jest.advanceTimersByTime(1000);
      sockets[2].onopen();
    });
    const replayRequests = global.fetch.mock.calls.filter(([url]) => url.includes("?after="));
    expect(replayRequests.map(([url]) => new URL(url).searchParams.get("after")))
      .toEqual(["31000-0", "31000-0"]);
    expect(replayRequests[0][1].signal.aborted).toBe(true);

    await act(async () => finishHistory[2]({
      ok: true, json: async () => [makeAlert(34), makeAlert(33), makeAlert(32)],
    }));
    expect(document.body.textContent).toContain("Showing 25 of 34");
    expect(document.body.textContent).toContain("Alert 32");

    metricsOk = false;
    metrics.detector.state = "stale";
    await act(async () => jest.advanceTimersByTime(5000));
    expect(document.body.textContent).toContain("Metrics unavailable");
    expect(document.body.textContent).toContain("Detector: Stale");
    expect(document.body.textContent).toContain("WebSocket: Connected");
  } finally {
    const root = createRoot.mock.results[0]?.value;
    if (root) act(() => root.unmount());
    createRoot.mockRestore();
    document.body.innerHTML = "";
    global.fetch = originalFetch;
    global.WebSocket = originalWebSocket;
    delete global.IS_REACT_ACT_ENVIRONMENT;
    jest.useRealTimers();
  }
});
