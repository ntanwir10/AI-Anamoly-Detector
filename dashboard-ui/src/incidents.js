const DEFAULT_WINDOW_MS = 5000;
const ALERTS_KEPT = 100;
const EVENT_ACTIVE_MS = 60_000;

export function windowLength(detector) {
  const { startMs, endMs } = detector?.lastWindow ?? {};
  return endMs > startMs ? endMs - startMs : DEFAULT_WINDOW_MS;
}

// The detector repeats an alert for every bad window. Show each problem once.
export function groupIncidents(alerts, windowMs = DEFAULT_WINDOW_MS) {
  const gap = Math.max(60_000, 4 * windowMs);
  const incidents = [];
  const latest = new Map();
  const oldestFirst = [...alerts].reverse();
  for (const { id, message, kind, source, service, timestamp } of oldestFirst) {
    const at = Date.parse(timestamp);
    const cause = JSON.stringify([message, kind, source, service]);
    let incident = latest.get(cause);
    if (!incident || at - incident.lastMs > gap) {
      incident = { id, message, kind, source, service, startMs: at, count: 0, ids: [] };
      latest.set(cause, incident);
      incidents.push(incident);
    }
    incident.lastMs = at;
    incident.count += 1;
    incident.ids.push(id);
  }
  // Older alerts are dropped, so the start of the oldest incident may be missing.
  if (alerts.length >= ALERTS_KEPT) incidents[0].startUnknown = true;
  return incidents.sort((a, b) => b.lastMs - a.lastMs);
}

// A traffic problem ends after clean windows. That uses the server's own times, so a wrong clock on
// this computer cannot hide it. Other alerts report one event, so they only stay active for a minute.
export function activeIncidents(incidents, detector, now = Date.now()) {
  const lastTrafficAlert = incidents.find(({ source }) => source === "model")?.lastMs ?? 0;
  const newest = Math.max(detector?.lastWindow?.endMs ?? 0, lastTrafficAlert);
  return incidents.filter(({ source, lastMs }) => (source === "model"
    ? newest - lastMs <= 4 * windowLength(detector)
    : now - lastMs <= EVENT_ACTIVE_MS));
}

function activeDetail({ connected, metricsStatus, detector, active }) {
  const others = active.length - 1;
  if (!connected || metricsStatus === "error") return "Can't reach the server, so this may be out of date. Reconnecting…";
  if (active[0].source === "model" && detector?.state === "stale") return "Traffic has stopped since, so it may not be over.";
  if (active[0].source === "model" && detector?.state === "unavailable") return "The detector is not running, so it may not be over.";
  if (others) return `${others} other ${others === 1 ? "problem is" : "problems are"} also active.`;
  return null;
}

export function summarize({ connected, historyStatus, metricsStatus, detector, incidents, now }) {
  const active = activeIncidents(incidents, detector, now);
  if (active.length) {
    return {
      tone: "critical",
      headline: active[0].message,
      detail: activeDetail({ connected, metricsStatus, detector, active }),
      incident: active[0],
    };
  }
  if (historyStatus === "loading" || metricsStatus === "loading") {
    return { tone: "neutral", headline: "Loading…" };
  }
  if (!connected && metricsStatus === "error") {
    return {
      tone: "warning", headline: "Can't reach the server",
      detail: "Anything shown here may be out of date. Reconnecting…",
    };
  }
  if (!connected || historyStatus === "unavailable") {
    return {
      tone: "warning", headline: "Alerts are not arriving",
      detail: "New problems may not show here yet. Reconnecting…",
    };
  }
  if (metricsStatus === "error") {
    return {
      tone: "warning", headline: "Metrics unavailable",
      detail: "Alerts still arrive, but the traffic numbers below are out of date.",
    };
  }
  switch (detector?.state) {
    case "active":
      return { tone: "ok", headline: "No problems detected" };
    case "warming_up":
      return {
        tone: "neutral",
        headline: `Learning normal traffic (${detector.cleanWindows} of ${detector.targetWindows})`,
        detail: "Outages are already reported. Smaller problems are reported once this finishes.",
      };
    case "idle":
      return { tone: "neutral", headline: "Waiting for the first traffic" };
    case "stale":
      return {
        tone: "warning", headline: "No recent traffic",
        detail: "Nothing is calling the service, or it stopped reporting.",
      };
    default:
      return {
        tone: "warning", headline: "The detector is not running",
        detail: "No new traffic problems will be reported until it is back.",
      };
  }
}

export function formatDuration(ms) {
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return seconds % 60 ? `${minutes}m ${seconds % 60}s` : `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return minutes % 60 ? `${hours}h ${minutes % 60}m` : `${hours}h`;
  return hours % 24 ? `${Math.floor(hours / 24)}d ${hours % 24}h` : `${Math.floor(hours / 24)}d`;
}

export function formatAgo(ms, now) {
  const elapsed = now - ms;
  if (elapsed < 5000) return "just now";
  return elapsed < 3_600_000 && elapsed >= 60_000
    ? `${Math.floor(elapsed / 60_000)}m ago`
    : `${formatDuration(elapsed)} ago`;
}

export function formatClock(ms, now) {
  const at = new Date(ms);
  const time = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  if (at.toDateString() === new Date(now).toDateString()) return time;
  return `${at.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
}
