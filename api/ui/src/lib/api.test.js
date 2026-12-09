import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, SignedOut, orderSpans, routeFromHash, href, parseTime } from './api';
afterEach(() => vi.unstubAllGlobals());

describe('same-origin API contract', () => {
  it('uses secure browser cookies and returns 204 without attempting JSON', async () => {
    const json = vi.fn(), fetch = vi.fn().mockResolvedValue({ ok: true, status: 204, json });
    vi.stubGlobal('fetch', fetch);
    expect(await api('/session', { method: 'DELETE' })).toBeNull();
    expect(fetch).toHaveBeenCalledWith('/api/session', expect.objectContaining({ credentials: 'same-origin', method: 'DELETE' }));
    expect(json).not.toHaveBeenCalled();
  });
  it('signals session expiry instead of treating it as an empty result', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 401 }));
    await expect(api('/logs')).rejects.toBeInstanceOf(SignedOut);
  });
  it('reports structured API validation errors in readable form', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 422, statusText: 'Unprocessable Entity', json: async () => ({ detail: [{ loc: ['body', 'threshold'], msg: 'must be positive' }] }) }));
    await expect(api('/rules', { method: 'POST', body: {} })).rejects.toThrow('threshold: must be positive');
  });
});

describe('telemetry navigation and timing', () => {
  it('round trips service names through hash queries', () => {
    const route = routeFromHash(href('logs', { service: 'api & worker', q: '<script>' }));
    expect(route.name).toBe('logs');
    expect(route.params.get('service')).toBe('api & worker');
    expect(route.params.get('q')).toBe('<script>');
  });
  it('respects explicit timestamp offsets and supports ClickHouse naive UTC timestamps', () => {
    expect(parseTime('2026-12-08T14:00:00+02:00').toISOString()).toBe('2026-12-08T12:00:00.000Z');
    expect(parseTime('2026-12-08 12:00:00').toISOString()).toBe('2026-12-08T12:00:00.000Z');
  });
  it('orders children under parents and does not lose spans with missing or cyclic parents', () => {
    const span = (span_id, parent_span_id, started_at) => ({ span_id, parent_span_id, started_at, duration_ns: 10 });
    const ordered = orderSpans([span('child', 'root', '2026-12-08T12:00:01Z'), span('root', '', '2026-12-08T12:00:00Z'), span('orphan', 'absent', '2026-12-08T12:00:02Z'), span('cycle', 'cycle', '2026-12-08T12:00:03Z')]);
    expect(ordered.map(row => [row.span_id, row.depth])).toEqual([['root', 0], ['child', 1], ['orphan', 0], ['cycle', 0]]);
  });
});
