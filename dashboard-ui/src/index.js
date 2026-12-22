import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { advanceAlertCursor, dashboardEndpoints, isAlert, mergeAlerts } from "./alert-feed";
import Breakdown from "./components/breakdown";
import { IncidentList, StatusBanner } from "./components/incidents";
import TrafficCard from "./components/traffic";
import { activeIncidents, groupIncidents, summarize, windowLength } from "./incidents";
import { breakdown, toWindows } from "./traffic";
import "./styles.css";

const endpoints = dashboardEndpoints(window.location, process.env.REACT_APP_BFF_URL);
const POLL_MS = 5000;
// The backend sends a heartbeat every 5 seconds. Stay under the 20 seconds without alerts that end an
// outage, or a dead connection would look like a recovery.
const SILENCE_MS = 15_000;

const SOURCE_STATUS = {
  baseline: "Collecting baseline",
  published: "Receiving metrics",
  idle: "No new requests",
  empty: "No series returned",
  reset: "Rebuilding the baseline",
  provider_error: "Provider unavailable",
  redis_error: "Redis write failed",
};

function useNow() {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

function useAlerts() {
  const [alerts, setAlerts] = useState([]);
  const [connected, setConnected] = useState(false);
  const [historyStatus, setHistoryStatus] = useState("loading");
  const dismissed = useRef(new Set());

  useEffect(() => {
    let historyRequest;
    let loadedSnapshot = false;
    let historySynchronized = false;
    let cursor = null;
    let liveCursor = null;
    let socket;
    let reconnectTimer;
    let silenceTimer;
    let reconnectDelay = 1000;

    const loadHistory = async () => {
      historyRequest?.abort();
      historySynchronized = false;
      setHistoryStatus("loading");
      const controller = new AbortController();
      historyRequest = controller;
      const url = new URL(endpoints.history);
      if (loadedSnapshot && cursor) url.searchParams.set("after", cursor);
      try {
        const response = await fetch(url.href, { signal: controller.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const alerts = await response.json();
        if (!Array.isArray(alerts)) throw new Error("Invalid alert history");
        if (controller.signal.aborted) return;
        loadedSnapshot = true;
        cursor = advanceAlertCursor(liveCursor, alerts);
        liveCursor = cursor;
        historySynchronized = true;
        setAlerts((previous) => mergeAlerts(previous, alerts.filter((alert) => !dismissed.current.has(alert?.id))));
        setHistoryStatus("loaded");
      } catch {
        if (!controller.signal.aborted) setHistoryStatus("unavailable");
      }
    };

    const connect = () => {
      socket = new WebSocket(endpoints.websocket);
      const heard = () => {
        clearTimeout(silenceTimer);
        silenceTimer = setTimeout(drop, SILENCE_MS);
      };
      socket.onopen = () => {
        heard();
        reconnectDelay = 1000;
        setConnected(true);
        loadHistory();
      };
      socket.onmessage = (event) => {
        heard();
        try {
          const alert = JSON.parse(event.data);
          if (!isAlert(alert)) return;
          liveCursor = advanceAlertCursor(liveCursor, [alert]);
          if (historySynchronized) cursor = liveCursor;
          setAlerts((previous) => mergeAlerts([alert], previous));
        } catch {
          console.warn("Ignored malformed alert frame");
        }
      };
      const lost = () => {
        clearTimeout(silenceTimer);
        historySynchronized = false;
        setConnected(false);
        if (!historyRequest) loadHistory();
        reconnectTimer = setTimeout(connect, reconnectDelay);
        reconnectDelay = Math.min(reconnectDelay * 2, 10000);
      };
      socket.onclose = lost;
      const drop = () => {
        // A dead connection may never report that it closed.
        socket.onopen = socket.onmessage = socket.onclose = null;
        socket.close();
        lost();
      };
    };
    connect();

    return () => {
      clearTimeout(reconnectTimer);
      clearTimeout(silenceTimer);
      historyRequest?.abort();
      socket.onopen = socket.onmessage = socket.onclose = null;
      socket.close();
    };
  }, []);

  const dismiss = (incidents) => {
    incidents.forEach(({ ids }) => ids.forEach((id) => dismissed.current.add(id)));
    setAlerts((previous) => previous.filter(({ id }) => !dismissed.current.has(id)));
  };
  return { alerts, connected, historyStatus, dismiss };
}

function useMetrics() {
  const [metrics, setMetrics] = useState({});
  const [detector, setDetector] = useState(null);
  const [windows, setWindows] = useState([]);
  const [status, setStatus] = useState("loading");

  useEffect(() => {
    let active = true;
    let pollTimer;
    let request;
    const read = async (url) => {
      const response = await fetch(url, { signal: request.signal });
      return { ok: response.ok, data: await response.json() };
    };
    const poll = async () => {
      request = new AbortController();
      const timeout = setTimeout(() => request.abort(), POLL_MS);
      const [counts, recent] = await Promise.allSettled([read(endpoints.metrics), read(endpoints.windows)]);
      clearTimeout(timeout);
      if (!active) return;
      // Keep the last known window. Without it, an outage that has ended would look current again.
      const latest = counts.value?.data?.detector;
      setDetector((previous) => ({ ...latest, lastWindow: latest?.lastWindow ?? previous?.lastWindow ?? null }));
      setStatus(counts.value?.ok ? "ok" : "error");
      if (counts.value?.ok) setMetrics(counts.value.data);
      if (recent.value?.ok) setWindows(toWindows(recent.value.data));
      pollTimer = setTimeout(poll, POLL_MS);
    };
    poll();
    return () => {
      active = false;
      clearTimeout(pollTimer);
      request.abort();
    };
  }, []);

  return { metrics, detector, windows, status };
}

// Same colours as the traffic chart.
function describeStatus(code) {
  if (code === "599") return { hint: "no response", color: "bg-red-500" };
  if (code >= "500") return { hint: "server error", color: "bg-red-500" };
  return code >= "400" ? { hint: "client error", color: "bg-blue-500" } : {};
}

function App() {
  const now = useNow();
  const { alerts, connected, historyStatus, dismiss } = useAlerts();
  const { metrics, detector, windows, status: metricsStatus } = useMetrics();

  const incidents = useMemo(() => groupIncidents(alerts, windowLength(detector)), [alerts, detector]);
  const active = activeIncidents(incidents, detector, now);
  const summary = summarize({ connected, historyStatus, metricsStatus, detector, incidents, now });

  useEffect(() => {
    document.title = `${summary.tone === "critical" ? "(!) " : ""}${summary.headline} | Anomaly detection`;
  }, [summary.tone, summary.headline]);

  const requests = Object.values(metrics.statusCodes ?? {}).reduce((sum, count) => sum + count, 0);
  const statuses = breakdown(metrics.statusCodes, requests)
    .map((row) => ({ ...row, ...describeStatus(row.label) }));
  const routes = breakdown(metrics.endpointFrequency, requests)
    .map((row) => ({ ...row, label: row.label.replace(":", " ") }));
  const listed = routes.reduce((sum, { count }) => sum + count, 0);
  if (requests > listed) {
    routes.push({ label: "Other routes", count: requests - listed, share: (requests - listed) / requests });
  }

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-4 sm:space-y-6 sm:p-6">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-semibold">Anomaly detection</h1>
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <span aria-hidden="true" className={`h-2 w-2 rounded-full ${connected ? "bg-green-500" : "bg-orange-500"}`} />
          {connected ? "Live" : "Connecting…"}
          {metrics.sourceHealth && ` · Prometheus: ${SOURCE_STATUS[metrics.sourceHealth] ?? "Status unavailable"}`}
        </p>
      </header>
      <main className="space-y-4 sm:space-y-6">
        <StatusBanner summary={summary} lastEnded={incidents[0]} now={now} />
        <div className="grid items-start gap-4 sm:gap-6 lg:grid-cols-3">
          <div className="min-w-0 space-y-4 sm:space-y-6 lg:col-span-2">
            <IncidentList incidents={incidents} active={active} historyStatus={historyStatus} now={now} onDismiss={dismiss} />
            <TrafficCard windows={windows} />
          </div>
          <div className="min-w-0 space-y-4 sm:space-y-6">
            <Breakdown title="Responses" note="Since counting began" rows={statuses} empty="No requests counted yet" />
            <Breakdown title="Routes" note="Since counting began" rows={routes} empty="No requests counted yet">
              {metrics.serviceCalls?.length > 0 && (
                <p className="mt-4 border-t border-border pt-3 text-xs text-muted-foreground">
                  Calls seen: {metrics.serviceCalls.map((call) => call.replace(":", " → ")).join(", ")}
                </p>
              )}
            </Breakdown>
          </div>
        </div>
      </main>
    </div>
  );
}

const root = createRoot(document.getElementById("root"));
root.render(<App />);
