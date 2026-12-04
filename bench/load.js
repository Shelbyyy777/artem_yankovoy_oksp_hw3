import http from 'k6/http';
import { check } from 'k6';
import { scenario } from 'k6/execution';
import { Counter, Rate, Trend } from 'k6/metrics';

const base = __ENV.BASE_URL || 'http://127.0.0.1:8800';
const rate = Number(__ENV.RATE || 1);
const warm = Number(__ENV.WARM || 10);
const seconds = Number(__ENV.SECONDS_MEASURE || 60);
const mode = __ENV.MODE || 'mixed';
const tag = __ENV.RUN || 'manual';
const span = 'from_at=2026-10-01T00:00:00&to_at=2027-10-01T00:00:00';
const cycle = [
  'slots', 'appointments', 'slots', 'card',
  'slots', 'appointments', 'slots', 'summary',
  'slots', 'appointments', 'slots', 'card',
  'slots', 'appointments', 'slots', 'book_cancel',
  'slots', 'appointments', 'slots', 'card',
];

const latency = new Trend('client_ms', true);
const requests = new Counter('target_requests');
const failures = new Rate('target_errors');
const started = new Counter('flows_started');
const finished = new Counter('flows_finished');
const slotHit = new Rate('slot_cache_hit');
export const options = {
  systemTags: ['status', 'method', 'name', 'scenario'],
  summaryTrendStats: ['count', 'med', 'p(95)', 'max'],
  scenarios: {
    [mode]: {
      executor: 'constant-arrival-rate', rate, timeUnit: '1s',
      duration: (warm + seconds) + 's', gracefulStop: '30s',
      preAllocatedVUs: 64, maxVUs: 512,
    },
  },
  thresholds: Object.fromEntries(
    ['slots', 'appointments', 'card', 'summary', 'book', 'cancel']
      .filter(x => mode === 'mixed' || x === 'slots')
      .map(x => ['client_ms{op:' + x + '}', ['max>=0']])
  ),
};

export function setup() {
  const r = http.post(base + '/api/login', JSON.stringify({
    username: __ENV.DEMO_USERNAME || 'artem_yankovoy',
    password: __ENV.DEMO_PASSWORD,
  }), { headers: { 'Content-Type': 'application/json' } });
  const jar = r.cookies.artem_yankovoy_session;
  if (r.status !== 200 || !jar || !jar.length) throw Error('Login failed: HTTP ' + r.status);
  return { cookie: jar[0].value };
}

function target(cookie, op, path, status, validate, body = null) {
  const begin = Date.now();
  const measured = begin - scenario.startTime >= warm * 1000;
  const r = http.request(body === null ? 'GET' : 'POST', base + path,
    body === null ? null : JSON.stringify(body), {
      headers: { 'Content-Type': 'application/json', Cookie: 'artem_yankovoy_session=' + cookie },
      timeout: '10s', tags: { name: op },
    });
  const elapsed = Date.now() - begin;
  let json;
  try { json = r.json(); } catch (_) { json = undefined; }
  const ok = check(r, { [op + ' contract']: r => r.status === status && json && validate(json) });
  if (measured) {
    latency.add(elapsed, { op });
    requests.add(1, { op });
    failures.add(!ok, { op });
    if (op === 'slots') slotHit.add(r.headers['X-Slots-Cache'] === 'HIT');
  }
  return ok ? json : null;
}

export default function(data) {
  const measured = Date.now() - scenario.startTime >= warm * 1000;
  if (measured) started.add(1);
  const op = mode === 'heavy' ? 'slots' : cycle[scenario.iterationInTest % cycle.length];
  const c = data.cookie;
  const paged = b => Array.isArray(b.items) && Number.isInteger(b.total) && b.page === 1 && b.size === 20;
  if (op === 'slots') target(c, op, '/api/slots?service_id=1&page=1&size=20&' + span, 200, paged);
  if (op === 'appointments') target(c, op, '/api/appointments?page=1&size=20&status=booked', 200, paged);
  if (op === 'card') target(c, op, '/api/appointments/1', 200, b => b.id === 1);
  if (op === 'summary') target(c, op, '/api/summary?' + span, 200, b => Array.isArray(b.specialists));
  if (op === 'book_cancel') {
    const sid = ((__VU - 1) % 200) + 1;
    const slot = (sid - 1) * 1000 + 998 + Math.floor((__VU - 1) / 200);
    const svc = ((sid - 1) * 3) % 30 + 1;
    const booked = target(c, 'book', '/api/appointments', 201,
      b => Number.isInteger(b.id) && b.slot_id === slot && b.status === 'booked',
      { slot_id: slot, service_id: svc, client_name: 'load3|' + tag + '|' + __VU + '|' + __ITER });
    if (booked) target(c, 'cancel', '/api/appointments/' + booked.id + '/cancel', 200,
      b => b.id === booked.id && b.status === 'cancelled', {});
  }
  if (measured) finished.add(1);
}

export function handleSummary(data) {
  return { [__ENV.SUMMARY_PATH || 'k6-summary.json']: JSON.stringify(data, null, 2) };
}
