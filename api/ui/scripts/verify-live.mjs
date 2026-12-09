// Read-only browser verification against the running local HTTPS stack.
// Logs in using the existing local Dex identity. Never writes app records.
import { chromium, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve } from 'node:path';

const root = resolve(import.meta.dirname, '../../..');
process.loadEnvFile(resolve(root, '.env'));
const origin = `https://127.0.0.1:${process.env.TRACEMELT_API_PORT || 8000}`;
const temporary = mkdtempSync(resolve(tmpdir(), 'tracemelt-ui-'));
const jar = resolve(temporary, 'cookies');
const output = resolve(root, '.impeccable/review');
mkdirSync(output, { recursive: true });
let browser;
try {
  const python = existsSync(resolve(root, '.venv/bin/python')) ? resolve(root, '.venv/bin/python') : 'python3';
  execFileSync(python, ['scripts/oidc-login.py', jar], { cwd: root, env: { ...process.env, TRACEMELT_OIDC_BASE_URL: origin }, stdio: 'pipe' });
  const cookies = readFileSync(jar, 'utf8').split('\n').filter(line => line && (!line.startsWith('#') || line.startsWith('#HttpOnly_'))).map(line => {
    const httpOnly = line.startsWith('#HttpOnly_');
    const [domain, , path, secure, expiration, name, value] = line.replace(/^#HttpOnly_/, '').split('\t');
    return { domain, path, name, value, secure: secure === 'TRUE', httpOnly, expires: Number(expiration) || -1, sameSite: 'Lax' };
  });
  browser = await chromium.launch({ channel: 'chrome' });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' });
  await context.addCookies(cookies);
  const page = await context.newPage(), errors = [], violations = [], badResponses = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
  page.on('response', response => { if (response.status() >= 400 && response.url().startsWith(origin)) badResponses.push(`${response.status()} ${new URL(response.url()).pathname}`); });
  await page.addInitScript(() => document.addEventListener('securitypolicyviolation', event => console.error(`CSP: ${event.violatedDirective} ${event.blockedURI}`)));
  for (const route of ['overview', 'traces', 'logs', 'metrics', 'events', 'alerts', 'settings']) {
    const response = await page.goto(`${origin}/#/${route}`);
    if (response) {
      expect(response.ok()).toBe(true);
      expect(response.headers()['content-security-policy']).toContain("default-src 'self'");
    }
    await expect(page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name: route[0].toUpperCase() + route.slice(1), exact: true })).toHaveAttribute('aria-current', 'page');
    await expect(page.locator('h1')).toBeVisible();
    await expect(page.getByText(/^Loading /)).toHaveCount(0, { timeout: 20000 });
    if (await page.getByRole('alert').count()) console.log(`live: ${route} error: ${await page.getByRole('alert').allTextContents()}`);
    await expect(page.getByRole('alert')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    console.log(`live: ${route} loaded`);
    if (route === 'overview') {
      await page.evaluate(() => document.fonts.ready);
      await page.screenshot({ path: resolve(output, 'desktop.png'), fullPage: true });
      const style = await page.locator('body').evaluate(element => ({ font: getComputedStyle(element).fontFamily, background: getComputedStyle(document.documentElement).backgroundColor }));
      expect(style.font).toContain('Mulish');
      console.log(`live: font ${style.font}; background ${style.background}`);
      const traceLink = page.getByRole('link').filter({ hasText: /POST|GET|checkout|charge/ }).first();
      if (await traceLink.count()) {
        await traceLink.click(); await expect(page.locator('.waterfall')).toBeVisible();
        await page.locator('.wf-row').first().click(); await expect(page.locator('.wf-detail')).toBeVisible();
        await page.screenshot({ path: resolve(output, 'trace-desktop.png'), fullPage: true });
      }
    }
    if (route === 'metrics' && await page.locator('[data-slot=chart]').count()) {
      await expect(page.locator('.recharts-surface')).toBeVisible();
      await page.locator('.recharts-surface').focus(); await page.keyboard.press('ArrowRight');
      await expect(page.locator('.chart-tooltip')).toBeVisible();
      await page.screenshot({ path: resolve(output, 'metrics-desktop.png'), fullPage: true });
      await page.getByRole('button', { name: 'Show as table' }).click();
      await expect(page.locator('.metric-panel table')).toBeVisible();
    }
  }
  for (const width of [390, 768, 1920]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
    for (const route of ['overview', 'metrics', 'settings']) {
      await page.goto(`${origin}/#/${route}`);
      await expect(page.locator('h1')).toBeVisible();
      await expect(page.getByText(/^Loading /)).toHaveCount(0, { timeout: 20000 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      if (width === 390 || (width === 1920 && route === 'overview')) await page.screenshot({ path: resolve(output, width === 390 ? (route === 'overview' ? 'mobile.png' : `${route}-mobile.png`) : 'wide.png'), fullPage: route !== 'settings' });
    }
    console.log(`live: ${width}px responsive checks passed`);
  }
  if (errors.length || violations.length || badResponses.length) throw new Error(JSON.stringify({ errors, violations, badResponses }));
  console.log('live: all routes, chart keyboard interaction, trace expansion, HTTPS/CSP and responsive checks passed');
} finally {
  await browser?.close();
  rmSync(temporary, { recursive: true, force: true });
}
