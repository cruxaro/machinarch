import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import type { APIRequestContext, Page } from '@playwright/test';

const visualDir = process.env.M5_VISUAL_DIR!;
const routes = ['operations', 'telemetry', 'incidents', 'evaluation', 'experiments'];

async function authorization() {
  const folder = join(process.env.M5_E2E_DIRECTORY!, 'credentials');
  const [entry] = await readdir(folder);
  if (!entry) throw new Error('Missing local verification credential');
  const token = (await readFile(join(folder, entry, 'credential'), 'ascii')).trim();
  return { token, headers: { Authorization: 'Bearer ' + token, 'X-Machinarch-Intent': 'control' } };
}

async function open(page: Page) {
  const { token } = await authorization();
  await page.goto('/operations');
  await page.getByLabel('Local bearer credential').fill(token);
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Operations' })).toBeVisible();
  const options = page.getByRole('combobox', { name: 'Saved detector', exact: true }).locator('option');
  await expect(options.first()).not.toHaveText('No saved detector');
  for (const name of ['Robust MAD', 'EWMA', 'PCA', 'Isolation Forest', 'TCN autoencoder']) {
    await expect(options.filter({ hasText: new RegExp('^' + name) }).first()).toBeAttached();
  }
}

async function session(request: APIRequestContext) {
  const { headers } = await authorization();
  const index = await request.get('/api/v1/replay/sessions', { headers });
  const current = (await index.json()).session;
  if (!current) throw new Error('Verification session was not opened');
  return {
    headers,
    path: '/api/v1/replay/sessions/' + current.id,
    current: async () => (await (await request.get('/api/v1/replay/sessions/' + current.id, { headers })).json()),
  };
}

test.afterEach(async ({ request }) => {
  const { headers } = await authorization();
  const index = await request.get('/api/v1/replay/sessions', { headers });
  const current = (await index.json()).session;
  if (current) await request.delete('/api/v1/replay/sessions/' + current.id, { headers });
});

test('captures five workstation pages with accepted real evidence', async ({ page, request }) => {
  test.setTimeout(130_000);
  await mkdir(visualDir, { recursive: true });
  const violations: string[] = [];
  const external: string[] = [];
  page.on('pageerror', error => violations.push(error.message));
  page.on('console', message => {
    if (message.type() === 'error' && /Content Security Policy/.test(message.text())) violations.push(message.text());
  });
  page.on('request', entry => { if (/^https?:/.test(entry.url()) && !entry.url().startsWith('http://127.0.0.1:')) external.push(entry.url()); });
  await open(page);
  await page.getByRole('combobox', { name: 'Gap delivery', exact: true }).selectOption('compress');
  await page.getByRole('button', { name: 'Open replay' }).click();
  await expect(page.getByRole('button', { name: 'Step', exact: true })).toBeEnabled({ timeout: 35_000 });
  await page.getByLabel('Replay position').fill('5170');
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  await expect(page.getByText('Position 5,170 · generation 2')).toBeVisible({ timeout: 35_000 });
  await page.getByRole('button', { name: 'Resume' }).click();
  const active = await session(request);
  await expect.poll(async () => (await active.current()).position, { timeout: 25_000 }).toBeGreaterThan(5230);
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Step', exact: true })).toBeEnabled();
  await page.locator('canvas').first().waitFor();

  const layouts: { route: string; width: number; scrollWidth: number }[] = [];
  async function capture(route: string) {
    for (const width of [1440, 1280, 820]) {
      await page.setViewportSize({ width, height: 1050 });
      await page.evaluate(() => document.fonts.ready.then(() => undefined));
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      layouts.push({ route, width, scrollWidth: await page.evaluate(() => document.documentElement.scrollWidth) });
      await page.screenshot({ path: join(visualDir, route + '-' + width + '.png'), fullPage: true, animations: 'disabled' });
    }
  }
  await capture(routes[0]!);
  for (const route of routes.slice(1)) {
    await page.getByRole('link', { name: new RegExp('^' + route + '$', 'i') }).click();
    await expect(page.getByRole('heading', { level: 1, name: new RegExp('^' + route + '$', 'i') })).toBeVisible();
    if (route === 'telemetry') {
      await page.getByRole('button', { name: 'Query telemetry' }).click();
      await expect(page.getByRole('table', { name: 'Historical telemetry records' })).toBeVisible();
    }
    if (route === 'incidents') {
      await page.getByRole('button', { name: '#1', exact: true }).click();
      await page.getByRole('button', { name: 'Export evidence' }).click();
      await expect(page.getByText('Evidence exported')).toBeVisible({ timeout: 20_000 });
    }
    if (route === 'evaluation') {
      await expect(page.getByRole('table', { name: 'Detector comparison' })).toBeVisible();
      await expect(page.getByText('Training seconds', { exact: true })).toBeVisible();
    }
    if (route === 'experiments') await expect(page.getByRole('table', { name: 'Saved numeric model artifacts' })).toBeVisible();
    await capture(route);
  }
  expect(external).toEqual([]);
  expect(violations).toEqual([]);
  await writeFile(join(visualDir, 'layout-verification.json'), JSON.stringify({ layouts, external, violations }, null, 2) + '\n');
});

test('measures a full accepted unpaced MetroPT-3 replay in Chromium', async ({ browser, page, request }) => {
  test.setTimeout(155_000);
  await mkdir(visualDir, { recursive: true });
  const before = performance.now();
  await open(page);
  const authAndLoadMs = performance.now() - before;
  const load = await page.evaluate(() => {
    const nav = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
    return { domContentLoadedMs: nav.domContentLoadedEventEnd, loadEventMs: nav.loadEventEnd };
  });
  await page.getByRole('combobox', { name: 'Playback speed', exact: true }).selectOption('unpaced');
  await page.getByRole('button', { name: 'Open replay' }).click();
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toBeEnabled({ timeout: 35_000 });
  await page.evaluate(() => {
    const timeline = { updates: 0, last: '', largestGap: 0, prior: performance.now() };
    Object.assign(window, { replayMeasurement: timeline });
    new MutationObserver(() => {
      const label = document.querySelector('.chart-foot .mono')?.textContent ?? '';
      if (timeline.last !== label) { timeline.updates++; timeline.last = label; }
    }).observe(document.getElementById('root')!, { subtree: true, childList: true, characterData: true });
    setInterval(() => {
      const now = performance.now();
      timeline.largestGap = Math.max(timeline.largestGap, now - timeline.prior);
      timeline.prior = now;
    }, 100);
  });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  const active = await session(request);
  await page.getByRole('button', { name: 'Start', exact: true }).click();
  const started = performance.now();
  const samples = [];
  let latest: Awaited<ReturnType<typeof active.current>>;
  do {
    latest = await active.current();
    const stats = await cdp.send('Performance.getMetrics');
    const measure = await page.evaluate(() => (window as typeof window & { replayMeasurement: {updates: number; largestGap: number} }).replayMeasurement);
    samples.push({
      elapsed_ms: performance.now() - started, position: latest.position,
      heap_bytes: stats.metrics.find(item => item.name === 'JSHeapUsedSize')?.value,
      chart_updates: measure.updates, timer_max_interval_ms: measure.largestGap,
    });
    if (latest.status === 'running') await new Promise(resolve => setTimeout(resolve, 3000));
  } while (latest.status === 'running');
  expect(latest.status).toBe('completed');
  expect(latest.position).toBe(660116);
  const retained = await page.locator('.chart-wrap [data-retained]').getAttribute('data-retained');
  const retainedCount = Number(retained);
  expect(retainedCount).toBeLessThanOrEqual(2048);
  await writeFile(join(visualDir, 'performance.json'), JSON.stringify({
    browser: browser.version(), authAndLoadMs, ...load, retainedCount,
    final_backend_diagnostics: latest.diagnostics, duration_ms: performance.now() - started,
    samples,
  }, null, 2) + '\n');
});
