// API clients for the two planes the console talks to.
//
//  * store   — the zero-knowledge vault (`/api/*`), authenticated by the
//              password session cookie plus an X-CSRF-Token header.
//  * gateway — the gateway admin plane (`/gw/*`), authenticated by a trusted
//              `vct_…` identity token sent as a Bearer header.
//
// Both are same-origin in production; serve.py proxies them to the store and
// the gateway respectively. In development Vite proxies them (see
// vite.config.js).

const STORE_BASE = (import.meta.env.VITE_VAULT_URL || '').replace(/\/$/, '');
const GW_BASE = (import.meta.env.VITE_VAULTGW_URL || '').replace(/\/$/, '');

const CSRF_KEY = 'vaultctl.csrf';
const GW_TOKEN_KEY = 'vaultctl.gwtoken';

function readSession(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}
function writeSession(key, val) {
  try {
    if (val) sessionStorage.setItem(key, val);
    else sessionStorage.removeItem(key);
  } catch { /* storage may be blocked */ }
}

// ── CSRF (store, state-changing requests) ──────────────────────────────────
let csrf = readSession(CSRF_KEY);
export function getCsrf() { return csrf; }
export function setCsrf(token) {
  csrf = token || null;
  writeSession(CSRF_KEY, csrf);
}
export function clearCsrf() { setCsrf(null); }

// ── Gateway operator token (trusted vct_…) ─────────────────────────────────
let gwToken = readSession(GW_TOKEN_KEY);
export function getGatewayToken() { return gwToken; }
export function setGatewayToken(token) {
  gwToken = (token || '').trim() || null;
  writeSession(GW_TOKEN_KEY, gwToken);
  return gwToken;
}
export function clearGatewayToken() { setGatewayToken(null); }

async function request(base, path, { method = 'GET', body = null, headers = {}, withCsrf = false } = {}) {
  const h = { ...headers };
  if (body !== null) h['Content-Type'] = 'application/json';
  if (withCsrf && method !== 'GET' && csrf) h['X-CSRF-Token'] = csrf;
  const opts = { method, headers: h, credentials: 'include' };
  if (body !== null) opts.body = JSON.stringify(body);
  try {
    const res = await fetch(base + path, opts);
    let data = null;
    try { data = await res.json(); } catch { /* not JSON */ }
    return { ok: res.ok, status: res.status, data };
  } catch (e) {
    return { ok: false, status: 0, data: { error: e?.message || 'network error' } };
  }
}

// ── Store client ───────────────────────────────────────────────────────────
export const store = {
  status: () => request(STORE_BASE, '/api/status'),
  setup: (password, confirm) => request(STORE_BASE, '/api/setup', { method: 'POST', body: { password, confirm } }),
  unlock: (password) => request(STORE_BASE, '/api/unlock', { method: 'POST', body: { password } }),
  lock: () => request(STORE_BASE, '/api/lock', { method: 'POST', withCsrf: true, body: {} }),
  entries: () => request(STORE_BASE, '/api/entries'),
  entry: (name) => request(STORE_BASE, '/api/entries/' + encodeURIComponent(name)),
  putEntry: (payload) => request(STORE_BASE, '/api/entries', { method: 'POST', body: payload, withCsrf: true }),
  patchEntry: (name, meta) => request(STORE_BASE, '/api/entries/' + encodeURIComponent(name), { method: 'PATCH', body: meta, withCsrf: true }),
  deleteEntry: (name) => request(STORE_BASE, '/api/entries/' + encodeURIComponent(name), { method: 'DELETE', withCsrf: true }),
  changePassword: (current, next, confirm) => request(STORE_BASE, '/api/change-password', { method: 'POST', body: { current, new: next, confirm }, withCsrf: true }),
  audit: (n = 100) => request(STORE_BASE, '/api/audit?n=' + encodeURIComponent(n)),
};

// ── Gateway client ─────────────────────────────────────────────────────────
function gwHeaders() {
  return gwToken ? { Authorization: 'Bearer ' + gwToken } : {};
}

export const gateway = {
  health: () => request(GW_BASE, '/gw/health'),
  whoami: () => request(GW_BASE, '/gw/whoami', { headers: gwHeaders() }),
  pending: () => request(GW_BASE, '/gw/pending', { headers: gwHeaders() }),
  approve: (id) => request(GW_BASE, '/gw/approve', { method: 'POST', headers: gwHeaders(), body: { id } }),
  deny: (id) => request(GW_BASE, '/gw/deny', { method: 'POST', headers: gwHeaders(), body: { id } }),
  principals: () => request(GW_BASE, '/gw/principals', { headers: gwHeaders() }),
  revoke: (name) => request(GW_BASE, '/gw/revoke', { method: 'POST', headers: gwHeaders(), body: { name } }),
  mint: (entry) => request(GW_BASE, '/gw/mint', { method: 'POST', headers: gwHeaders(), body: { entry } }),
};
