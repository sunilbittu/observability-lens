export class SignedOut extends Error {}

export async function api(path, { method = 'GET', body, signal } = {}) {
  const response = await fetch(`/api${path}`, {
    method, signal, credentials: 'same-origin',
    headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401) throw new SignedOut('Your session has expired. Sign in again.');
  if (!response.ok) {
    let detail = response.statusText || `Request failed (${response.status})`;
    try { detail = (await response.json()).detail || detail; } catch { /* use HTTP message */ }
    if (Array.isArray(detail)) detail = detail.map(item => `${item.loc?.slice(1).join('.') || 'Input'}: ${item.msg}`).join('; ');
    throw new Error(typeof detail === 'string' ? detail : 'The request was rejected. Check your input.');
  }
  return response.status === 204 ? null : response.json();
}

export function qs(values) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) if (value !== '' && value != null && value !== false) params.set(key, value);
  return params.toString();
}

export const RANGES = [['15m', 15], ['1h', 60], ['6h', 360], ['24h', 1440], ['7d', 10080], ['90d', 129600]];
export const rangeWords = value => ({ 15: '15 minutes', 60: 'hour', 360: '6 hours', 1440: '24 hours', 10080: '7 days', 129600: '90 days' })[value];
export const parseTime = value => new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`);
export function clock(value, milliseconds = false) {
  const d = parseTime(value);
  return d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit', ...(milliseconds ? { fractionalSecondDigits: 3 } : {}) });
}
export function dayClock(value) {
  if (!value) return 'never';
  const d = parseTime(value);
  if (Number.isNaN(d.getTime())) return 'Unknown time';
  return `${d.toDateString() === new Date().toDateString() ? '' : `${d.toLocaleDateString('en', { month: 'short', day: 'numeric' })} `}${clock(value)}`;
}
export const count = value => Number(value).toLocaleString('en');
export const plural = (value, singular) => `${count(value)} ${singular}${Number(value) === 1 ? '' : 's'}`;
export function num(value) {
  if (value == null || !Number.isFinite(Number(value))) return 'No value';
  const n = Number(value), a = Math.abs(n);
  return n.toFixed(a >= 100 ? 0 : a >= 10 ? 1 : 2);
}
export function dur(value) {
  const n = Number(value);
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)} s`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)} ms`;
  if (n >= 1e3) return `${Math.round(n / 1e3)} µs`;
  return `${n} ns`;
}

export function routeFromHash(hash = location.hash) {
  const [path, query] = hash.replace(/^#\/?/, '').split('?');
  const [name = 'overview', id] = path.split('/');
  return { name: name || 'overview', id, params: new URLSearchParams(query || '') };
}
export function href(path, params = {}) { const query = qs(params); return `#/${path}${query ? `?${query}` : ''}`; }
export function go(path, params) {
  location.hash = href(path, params);
  // Controlled inputs must receive the new route during their change event.
  // The native hashchange arrives later, after React restores checkbox state.
  window.dispatchEvent(new Event('tracemelt:navigate'));
}

// Preserve identity across filtering and refreshes; use a fallback after six series.
const serviceOrder = [];
export function serviceColor(name) {
  let index = serviceOrder.indexOf(name);
  if (index < 0) { index = serviceOrder.length; serviceOrder.push(name); }
  return index < 6 ? `var(--s${index + 1})` : 'var(--ink-3)';
}
export function primeColors(rows) {
  rows.slice().sort((a, b) => b.spans - a.spans || a.service.localeCompare(b.service)).forEach(row => serviceColor(row.service));
}

export function orderSpans(input) {
  const spans = input.map(span => ({ ...span, t0: parseTime(span.started_at).getTime() * 1e6, d: Number(span.duration_ns) }));
  const ids = new Set(spans.map(span => span.span_id)), children = new Map(), roots = [], visited = new Set(), ordered = [];
  for (const span of spans) {
    if (span.parent_span_id && ids.has(span.parent_span_id)) {
      if (!children.has(span.parent_span_id)) children.set(span.parent_span_id, []);
      children.get(span.parent_span_id).push(span);
    } else roots.push(span);
  }
  const walk = (span, depth) => {
    if (visited.has(span.span_id)) return;
    visited.add(span.span_id); ordered.push({ ...span, depth });
    (children.get(span.span_id) || []).sort((a, b) => a.t0 - b.t0).forEach(child => walk(child, depth + 1));
  };
  roots.sort((a, b) => a.t0 - b.t0).forEach(span => walk(span, 0));
  spans.forEach(span => walk(span, 0));
  return ordered;
}
