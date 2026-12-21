const FEATURES = 20;

const share = (values) => Math.min(1, values.reduce((sum, value) => sum + value, 0));

// Fingerprint order is documented in docs/ARCHITECTURE.md.
export function toWindows(fingerprints) {
  if (!Array.isArray(fingerprints)) return [];
  return fingerprints
    .filter(({ fingerprint, timestampRaw }) => Number.isFinite(timestampRaw)
      && Array.isArray(fingerprint) && fingerprint.length === FEATURES && fingerprint.every(Number.isFinite))
    .map(({ fingerprint, timestampRaw, streamId }) => ({
      id: streamId,
      at: timestampRaw,
      clientErrors: share(fingerprint.slice(9, 15)),
      serverErrors: share(fingerprint.slice(15, 19)),
      rate: fingerprint[19],
    }))
    .sort((a, b) => a.at - b.at);
}

export function axisMax(value, steps) {
  return steps.find((step) => value <= step) ?? 10 ** Math.ceil(Math.log10(value));
}

// Lines break where windows are missing, so a silent period does not look like steady traffic.
export function linePaths(windows, field, max, { width, height }) {
  if (windows.length < 2) return [];
  const first = windows[0].at;
  const span = windows[windows.length - 1].at - first || 1;
  const steps = windows.slice(1).map(({ at }, index) => at - windows[index].at).sort((a, b) => a - b);
  const usual = steps[Math.floor(steps.length / 2)];
  const lines = [];
  windows.forEach((window, index) => {
    const x = ((window.at - first) / span) * width;
    const y = height - Math.min(1, window[field] / max) * height;
    const broken = index === 0 || window.at - windows[index - 1].at > 3 * usual;
    if (broken) lines.push([]);
    lines[lines.length - 1].push(`${x.toFixed(1)},${y.toFixed(1)}`);
  });
  return lines.map((points) => `M${points.join("L")}${points.length === 1 ? "h0.1" : ""}`);
}

export function breakdown(counts, total) {
  return Object.entries(counts ?? {})
    .map(([label, count]) => ({ label, count, share: total ? count / total : 0 }))
    .sort((a, b) => b.count - a.count);
}
