import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';

assert.match(process.env.COMPOSE_PROJECT_NAME ?? '', /^anomaly-smoke-.+$/);
assert.equal(process.env.COMPOSE_FILE, 'docker-compose.yml:tests/docker-compose.smoke.yml');

function compose(args, env = {}) {
  return execFileSync('docker', ['compose', ...args], {
    encoding: 'utf8',
    env: { ...process.env, ...env },
    stdio: ['ignore', 'pipe', 'inherit'],
    timeout: 90_000,
  }).trim();
}

function redis(...args) {
  return compose(['exec', '-T', 'redis-stack', 'redis-cli', '--raw', ...args]);
}

function origin(service, port) {
  return `http://${compose(['port', service, String(port)])}`;
}

async function request(url, status = 200) {
  // Compose operations can outlast the HTTP servers' idle keep-alive timeouts.
  const response = await fetch(url, {
    headers: { Connection: 'close' },
    signal: AbortSignal.timeout(8_000),
  }).catch((error) => {
    throw new TypeError(`Could not reach ${url}`, { cause: error });
  });
  assert.equal(response.status, status, url);
  return response;
}

const json = async (url) => (await request(url)).json();

async function eventually(label, check, timeout = 60_000) {
  const deadline = performance.now() + timeout;
  do {
    const result = await check();
    if (result) return result;
    await delay(500);
  } while (performance.now() < deadline);
  assert.fail(label);
}

const collector = origin('data-collector', 4000);
let bff = origin('dashboard-bff', 8080);
const api = (path) => json(bff + path);
const dashboard = origin('dashboard-ui', 3000);
await eventually('UI did not start', async () => {
  try {
    return await request(dashboard);
  } catch (error) {
    if (error instanceof TypeError) return false;
    throw error;
  }
});
await request(origin('service-b', 3000) + '/health');
assert.equal((await json(`${collector}/health`)).status, 'healthy');
assert.equal((await api('/health')).alert_subscription, 'subscribed');
assert.equal(redis('CONFIG', 'GET', 'appendonly'), 'appendonly\nyes');

const detector = 'anomaly-detector:v1';
await eventually('Detector did not train on four clean windows', () =>
  JSON.parse(redis('HGET', detector, 'training') || '[]').length === 4);
const trainedCursor = redis('HGET', detector, 'cursor');
await eventually('Detector did not consume another baseline window', () =>
  redis('HGET', detector, 'cursor') !== trainedCursor);
const fingerprints = await api('/api/fingerprints');
assert.ok(fingerprints.length > 0 && fingerprints.every(({ fingerprint }) =>
  fingerprint.length === 20 && fingerprint.every(Number.isFinite)));
const metrics = await api('/redis-data');
assert.ok(metrics.endpointFrequency['GET:/api/data'] > 0);
assert.ok(metrics.statusCodes['200'] > 0);
assert.deepEqual(await api('/api/anomalies'), []);
console.log('Healthy demo trained on clean traffic and reported zero alerts.');

const stream = 'system-fingerprints';
const incidentVector = Array(20).fill(0);
incidentVector[15] = 1;
incidentVector[19] = 1;
redis('XADD', stream, '*', 'data', JSON.stringify(incidentVector));
const malformed = redis('XADD', stream, '*', 'schema_version', '1', 'window_start_ms', '0',
  'window_end_ms', '1000', 'sample_count', '1', 'data', '{');
const [malformedTime, malformedSequence] = malformed.split('-').map(BigInt);
await eventually('Detector did not consume the legacy and malformed windows', () => {
  const [time, sequence] = redis('HGET', detector, 'cursor').split('-').map(BigInt);
  return time > malformedTime || (time === malformedTime && sequence >= malformedSequence);
});
assert.deepEqual(await api('/api/anomalies'), []);
assert.ok((await api('/api/fingerprints')).every(({ streamId }) => streamId !== malformed));
console.log('Legacy and malformed windows produced no alerts and did not stall the detector.');

const ws = new WebSocket(bff.replace('http:', 'ws:') + '/ws');
let liveAlert;
ws.addEventListener('message', (event) => {
  const alert = JSON.parse(event.data);
  if (alert.source === 'model') liveAlert ??= alert;
});
let incident;
try {
  await eventually('Dashboard WebSocket did not open', () => ws.readyState === WebSocket.OPEN, 8_000);
  compose(['up', '--detach', '--no-deps', 'service-a'], { DEMO_MODE: 'incident' });
  const { ts, ...alert } = await eventually('Incident did not reach WebSocket', () => liveAlert);
  incident = alert;
  assert.equal(ts, incident.timestamp);
  assert.equal(incident.severity, 'high');
  assert.match(incident.id, /^\d+-\d+$/);
  assert.deepEqual((await api('/api/anomalies')).find(({ id }) => id === incident.id), incident);
  const incidentMetrics = await api('/redis-data');
  assert.ok(incidentMetrics.endpointFrequency['GET:/api/error'] > 0);
  assert.ok(incidentMetrics.statusCodes['500'] > 0);
} finally {
  ws.close();
}
console.log('Generated incident reached HTTP history and WebSocket with the same Redis ID.');

compose(['stop', 'service-a', 'dashboard-bff']);
const marker = redis('XADD', 'anomaly-alerts', '*',
  'message', 'Alert written while the dashboard was stopped', 'severity', 'high', 'source', 'smoke');
compose(['up', '--detach', '--no-deps', '--wait', '--wait-timeout', '60', 'dashboard-bff']);
bff = origin('dashboard-bff', 8080);
assert.deepEqual((await api('/api/anomalies')).find(({ id }) => id === incident.id), incident);
const replay = await api(`/api/anomalies?after=${incident.id}`);
assert.ok(replay.some(({ id }) => id === marker));
assert.ok(replay.every(({ id }) => id !== incident.id));
console.log('BFF restart preserved the incident and replayed the alert written during downtime.');

redis('FLUSHALL');
await eventually('Collector did not restore its counters after Redis lost its data', async () =>
  (await fetch(`${collector}/health`, { headers: { Connection: 'close' } })).ok, 15_000);
await request(`${collector}/forward/service-b/api/data`);
assert.equal((await api('/redis-data')).statusCodes['200'], 1);
console.log('Counting resumed after Redis lost its data, with no restart.');

compose(['stop', 'service-b']);
const before = (await api('/redis-data')).statusCodes['599'] ?? 0;
await request(`${collector}/forward/service-b/api/data`, 502);
assert.equal((await api('/redis-data')).statusCodes['599'], before + 1);
console.log('Downstream transport failure returned HTTP 502 and recorded status 599.');
