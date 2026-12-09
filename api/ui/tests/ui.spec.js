import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const TRACE = 'a'.repeat(32);
const timestamp = '2026-12-08T17:04:12Z';
const traces = [{ trace_id: TRACE, started_at: timestamp, first_span: 'POST /charge', first_service: 'payments', duration_ns: 842000000, spans: 2, error_spans: 1 }];
const services = [{ service: 'storefront', spans: 6240, error_spans: 18 }, { service: 'payments', spans: 4160, error_spans: 62 }, { service: 'inventory', spans: 2080, error_spans: 4 }];
const rule = { id: 'rule-1', name: 'service-errors', enabled: true, config: { name: 'service-errors', signal: 'error_spans', threshold: 5, group_by: ['service'] } };

async function mockAPI(page, role = 'admin') {
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url()), path = url.pathname.replace('/api', '');
    let data = [];
    if (path === '/auth-mode') data = { oidc: false };
    else if (path === '/session') data = { email: 'demo@tracemelt.local', role, teams: [] };
    else if (path === '/services') data = services;
    else if (path === '/traces') data = traces;
    else if (path === `/traces/${TRACE}`) data = [
      { span_id: 'root', parent_span_id: '', service: 'payments', name: 'POST /charge', started_at: timestamp, duration_ns: 842000000, is_error: true, kind: 'SPAN_KIND_SERVER', attributes: { 'http.status_code': 500 }, status_message: 'Payment provider timeout' },
      { span_id: 'child', parent_span_id: 'root', service: 'inventory', name: 'GET /stock', started_at: timestamp, duration_ns: 200000000, is_error: 0, kind: 'SPAN_KIND_CLIENT', attributes: {} },
    ];
    else if (path === '/logs' || path === '/events') data = [{ timestamp, severity: 'ERROR', service: 'payments', body: '<img src=x onerror=alert(1)>', trace_id: TRACE, attributes: { 'event.name': 'checkout.failed' } }];
    else if (path === '/metrics') data = [{ name: 'request.duration', type: 'histogram', chartable: true }, { name: 'queue.depth', type: 'gauge', chartable: true }, { name: 'requests.total', type: 'sum', chartable: false }];
    else if (path.startsWith('/metrics/')) data = [0, 1, 2].flatMap(index => ['payments', 'inventory'].map(service => ({ bucket: new Date(Date.parse(timestamp) + index * 60000).toISOString(), service, avg: 15 + index, min: 5, max: 50, p50: 10, p90: 30, p95: 40, p99: 50, count: 100 })));
    else if (path === '/rules') data = [rule];
    else if (path === '/alert-states') data = [{ rule: rule.name, series_key: '{}', status: 'firing', value: 6, last_evaluated_at: timestamp }];
    else if (path === '/users') data = [{ email: 'demo@tracemelt.local', role, updated_at: timestamp }];
    else if (path === '/teams') data = [{ id: 'team-1', name: 'payments', description: '', tenant_id: 'payments', services: ['payments'], members: [{ email: 'demo@tracemelt.local', role: 'admin' }] }];
    else if (path === '/service-accounts') data = [{ id: 'account-1', name: 'payments', enabled: true, team: 'payments', last_used_at: timestamp }];
    else if (path === '/quotas') data = [{ tenant_id: 'payments', requests_per_minute: 100, bytes_per_day: 10000, max_metric_series: 500, bytes_today: 2000, active_series: 25 }];
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify(data) });
  });
}

test('overview uses real links, sortable tables, persisted ranges and safe text rendering', async ({ page }) => {
  await mockAPI(page);
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('12,480 spans');
  await page.getByRole('button', { name: 'Sort by Spans', exact: true }).first().click();
  await expect(page.getByRole('table', { name: 'Service health' }).locator('tbody tr').first()).toContainText('inventory');
  await page.getByRole('button', { name: '7d', exact: true }).click();
  await expect(page.getByRole('button', { name: '7d', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.reload();
  await expect(page.getByRole('button', { name: '7d', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name: 'Logs', exact: true }).click();
  await expect(page.getByRole('table', { name: 'Log records' })).toContainText('<img src=x onerror=alert(1)>');
  await expect(page.locator('main img')).toHaveCount(0);
});

test('filters, search and trace details preserve the investigation workflow', async ({ page }) => {
  await mockAPI(page); await page.goto('/#/traces');
  await page.getByLabel('Service', { exact: true }).selectOption('payments');
  await page.getByLabel('Failed only').check();
  await expect(page).toHaveURL(/service=payments&errors=1/);
  await page.getByRole('link', { name: 'POST /charge', exact: true }).click();
  const span = page.getByRole('button', { name: 'POST /charge, payments, 842 ms, failed', exact: true });
  await span.click(); await expect(page.getByText('Payment provider timeout')).toBeVisible();
  await span.click(); await expect(page.getByText('Payment provider timeout')).not.toBeVisible();
  const successful = page.getByRole('button', { name: 'GET /stock, inventory, 200 ms', exact: true });
  await expect(successful.locator('.wf-name')).toHaveText('GET /stock');
  await successful.click();
  await expect(page.locator('.wf-detail .error')).toHaveCount(0);
  expect(await page.locator('.wf-detail').evaluate(element => [...element.childNodes].filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join(''))).toBe('');
  await page.getByRole('link', { name: 'Logs', exact: true }).click();
  await page.getByLabel('Search log messages').fill('timeout & failure');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(page).toHaveURL(/q=timeout\+%26\+failure/);
  await page.getByRole('link', { name: 'Open trace', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('POST /charge');
});

test('shadcn charts support statistic selection, keyboard focus, service selection and data tables', async ({ page }) => {
  await mockAPI(page); await page.goto('/#/metrics?name=request.duration');
  await expect(page.locator('[data-slot=chart] svg.recharts-surface')).toBeVisible();
  await page.getByRole('button', { name: 'P95', exact: true }).click();
  await expect(page.getByRole('button', { name: 'P95', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.locator('[data-slot=chart] svg.recharts-surface').focus();
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('.chart-tooltip')).toBeVisible();
  await page.getByRole('button', { name: 'Show as table' }).click();
  await expect(page.getByRole('table', { name: 'request.duration values' })).toBeVisible();
  await page.getByRole('button', { name: 'Show chart' }).click();
  await page.getByRole('button', { name: 'queue.depth', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'queue.depth', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'P95', exact: true })).toHaveCount(0);
});

test('management supports editor validation, rule state and tenant quotas', async ({ page }) => {
  await mockAPI(page); await page.goto('/#/alerts');
  await page.getByText('Create or edit a rule', { exact: true }).click();
  await page.getByLabel('Rule JSON', { exact: false }).fill('{invalid');
  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  const mutations = [];
  page.on('request', request => { if (request.method() !== 'GET') mutations.push(request.url()); });
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  expect(mutations).toEqual([]);
  const edit = page.getByRole('table', { name: 'Rules', exact: true }).getByRole('button', { name: 'Edit', exact: true });
  await edit.click();
  await expect(page.getByLabel('Rule JSON', { exact: false })).toHaveValue(/service-errors/);
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Requests per minute for payments').fill('250');
  const request = page.waitForRequest(request => request.url().endsWith('/api/quotas/payments') && request.method() === 'PUT');
  await page.getByRole('table', { name: 'Tenant quotas' }).getByRole('button', { name: 'Save', exact: true }).click();
  expect((await request).postDataJSON()).toEqual({ requests_per_minute: 250, bytes_per_day: 10000, max_metric_series: 500 });
});

test('viewer permissions, recoverable API errors and empty states are explicit', async ({ page }) => {
  await mockAPI(page, 'viewer'); await page.goto('/#/settings');
  await expect(page.getByRole('link', { name: 'Settings', exact: true })).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveText('Admin role required.');
  await page.route('**/api/traces?**', route => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Storage unavailable' }) }));
  await page.getByRole('link', { name: 'Traces', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Storage unavailable');
  await page.route('**/api/traces?**', route => route.fulfill({ contentType: 'application/json', body: '[]' }));
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('No traces');
  await page.getByRole('link', { name: 'Alerts', exact: true }).click();
  await expect(page.getByText('Create or edit a rule', { exact: true })).toHaveCount(0);
});

test('mobile routes keep all controls reachable without page overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 }); await mockAPI(page);
  for (const route of ['overview', 'traces', 'logs', 'metrics', 'events', 'alerts', 'settings']) {
    await page.goto(`/#/${route}`);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Sign out', exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
});

test('all primary routes pass automated accessibility checks', async ({ page }) => {
  await mockAPI(page);
  for (const route of ['overview', 'traces', 'logs', 'metrics', 'events', 'alerts', 'settings']) {
    await page.goto(`/#/${route}`);
    await expect(page.getByText(/^Loading /)).toHaveCount(0);
    const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(results.violations.map(violation => ({ id: violation.id, nodes: violation.nodes.map(node => node.target) }))).toEqual([]);
  }
});

test('administration forms preserve one-time tokens and send explicit management actions', async ({ page }) => {
  await mockAPI(page);
  await page.route('**/api/service-accounts', route => route.request().method() === 'POST'
    ? route.fulfill({ contentType: 'application/json', body: JSON.stringify({ id: 'new-account', name: 'test-service', token: 'test-once-only-token' }) }) : route.fallback());
  await page.goto('/#/settings');
  await page.getByLabel('Service account name').fill('test-service');
  await page.getByRole('button', { name: 'Create account', exact: true }).click();
  await expect(page.getByRole('region', { name: 'New service account token' })).toContainText('test-once-only-token');
  await page.getByRole('button', { name: 'Dismiss', exact: true }).click();
  await expect(page.getByText('test-once-only-token')).toHaveCount(0);
  await page.getByLabel('User email', { exact: true }).fill('viewer@example.com');
  await page.getByLabel('User role', { exact: true }).selectOption('viewer');
  const role = page.waitForRequest(request => request.url().endsWith('/api/users/viewer%40example.com') && request.method() === 'PUT');
  await page.getByRole('button', { name: 'Set role', exact: true }).click();
  expect((await role).postDataJSON()).toEqual({ role: 'viewer' });
  await page.getByRole('table', { name: 'Teams', exact: true }).getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(page.getByLabel('Team JSON', { exact: false })).toHaveValue(/tenant_id/);
  const team = page.waitForRequest(request => request.url().endsWith('/api/teams/team-1') && request.method() === 'PUT');
  await page.getByRole('button', { name: 'Save team', exact: true }).click();
  expect((await team).postDataJSON().tenant_id).toBe('payments');
});

test('rule state, silences and sign-out controls make their intended requests', async ({ page }) => {
  await mockAPI(page); await page.goto('/#/alerts');
  const disable = page.waitForRequest(request => request.url().endsWith('/api/rules/rule-1') && request.method() === 'PATCH');
  await page.getByRole('table', { name: 'Rules', exact: true }).getByRole('button', { name: 'Disable', exact: true }).click();
  expect((await disable).postDataJSON()).toEqual({ enabled: false });
  await page.getByLabel('Silence reason').fill('Maintenance window');
  const silence = page.waitForRequest(request => request.url().endsWith('/api/silences') && request.method() === 'POST');
  await page.getByRole('button', { name: 'Silence', exact: true }).click();
  expect((await silence).postDataJSON().comment).toBe('Maintenance window');
  const signOut = page.waitForRequest(request => request.url().endsWith('/api/session') && request.method() === 'DELETE');
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await signOut;
  await expect(page.getByLabel('API token', { exact: true })).toBeVisible();
});
