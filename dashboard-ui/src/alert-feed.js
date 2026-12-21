export function dashboardEndpoints(page, backendUrl) {
  const defaultBackend = page.protocol === "https:"
    ? page.origin
    : `http://${page.hostname}:8080`;
  const backend = new URL(backendUrl || defaultBackend, page.origin);
  const websocket = new URL("/ws", backend);
  websocket.protocol = backend.protocol === "https:" ? "wss:" : "ws:";

  return {
    history: new URL("/api/anomalies", backend).href,
    metrics: new URL("/redis-data", backend).href,
    windows: new URL("/api/fingerprints", backend).href,
    websocket: websocket.href,
  };
}

export function isAlert(alert) {
  return alert != null &&
    (typeof alert.id === "string" || typeof alert.id === "number") &&
    typeof alert.message === "string" &&
    typeof alert.timestamp === "string" &&
    Number.isFinite(Date.parse(alert.timestamp));
}

function streamIdParts(id) {
  if (typeof id !== "string" || !/^\d{1,20}-\d{1,20}$/.test(id)) return null;
  return id.split("-").map(BigInt);
}

function compareStreamIds(a, b) {
  for (const index of [0, 1]) {
    if (a[index] < b[index]) return -1;
    if (a[index] > b[index]) return 1;
  }
  return 0;
}

export function advanceAlertCursor(cursor, alerts) {
  let latest = cursor;
  let high = streamIdParts(cursor);
  for (const alert of alerts) {
    if (!isAlert(alert)) continue;
    const parts = streamIdParts(alert.id);
    if (parts && (!high || compareStreamIds(parts, high) > 0)) {
      latest = alert.id;
      high = parts;
    }
  }
  return latest;
}

export function mergeAlerts(first, second) {
  const alerts = new Map();
  for (const alert of [...first, ...second]) {
    if (isAlert(alert) && !alerts.has(alert.id)) alerts.set(alert.id, alert);
  }

  return [...alerts.values()]
    .sort((a, b) => {
      const difference = Date.parse(b.timestamp) - Date.parse(a.timestamp);
      if (difference) return difference;
      const firstId = streamIdParts(a.id);
      const secondId = streamIdParts(b.id);
      return firstId && secondId ? compareStreamIds(secondId, firstId) : 0;
    })
    .slice(0, 100);
}
