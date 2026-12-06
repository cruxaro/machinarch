import { readFile, readdir } from 'node:fs/promises';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

async function credential() {
  const folder = join(process.env.M5_E2E_DIRECTORY!, 'credentials');
  const [session] = await readdir(folder);
  if (!session) throw new Error('Missing isolated test credential');
  return (await readFile(join(folder, session, 'credential'), 'ascii')).trim();
}

async function connect(page: Page, path = '/operations') {
  await page.goto(path);
  await page.getByLabel('Local bearer credential').fill(await credential());
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Connect to the local engine' })).toHaveCount(0);
}

const paths = ['/operations', '/telemetry', '/incidents', '/evaluation', '/experiments'];

test.afterEach(async ({ request }) => {
  const headers = { Authorization: 'Bearer ' + await credential(), 'X-Machinarch-Intent': 'control' };
  const response = await request.get('/api/v1/replay/sessions', { headers });
  if (response.ok()) {
    const active = (await response.json()).session;
    if (active) await request.delete('/api/v1/replay/sessions/' + active.id, { headers });
  }
});

test('public shell, protected API and a strict same-origin policy', async ({ page, request }) => {
  for (const path of paths) {
    const response = await request.get(path);
    expect(response.status()).toBe(200);
    expect(response.headers()['content-security-policy']).toContain("frame-ancestors 'none'");
    expect(response.headers()['content-security-policy']).not.toContain('unsafe-eval');
    expect(response.headers()['referrer-policy']).toBe('no-referrer');
    expect(response.headers()['x-content-type-options']).toBe('nosniff');
    expect(await response.text()).not.toContain(await credential());
  }
  expect((await request.get('/api/v1/info')).status()).toBe(401);
  expect((await request.get('/operations', { headers: { Host: 'example.com' } })).status()).toBe(421);
  expect((await request.get('/operations', { headers: { Origin: 'https://example.com' } })).status()).toBe(403);
  const token = await credential();
  expect((await request.post('/api/v1/replay/sessions', { headers: { Authorization: 'Bearer ' + token },
    data: { dataset: 'synthetic' } })).status()).toBe(403);
  expect((await request.get('/workstation-assets/%2e%2e%2fcredentials/session/private')).ok()).toBe(false);
  expect((await request.get('/workstation-assets/manifest.json')).status()).toBe(404);
  await page.goto('/operations');
  await page.getByLabel('Local bearer credential').fill('not-a-valid-local-credential');
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('Enter the current local credential.');
  await expect(page.getByLabel('Local bearer credential')).toHaveValue('');
});

test('real replay controls, one stream across routes, seek failure and model switch', async ({ page, request }) => {
  const offOrigin: string[] = [];
  const errors: string[] = [];
  let streams = 0;
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', entry => {
    if (!entry.url().startsWith(page.url().split('/').slice(0, 3).join('/')) && !entry.url().startsWith('data:')) {
      if (!entry.url().startsWith('http://127.0.0.1:')) offOrigin.push(entry.url());
    }
    if (entry.url().endsWith('/events')) streams++;
  });
  await connect(page);
  await page.getByRole('combobox', { name: 'Dataset', exact: true }).selectOption('synthetic');
  const model = page.getByRole('combobox', { name: 'Saved detector', exact: true });
  await expect(model.locator('option').first()).not.toHaveText('No saved detector');
  const options = await model.locator('option').allTextContents();
  await model.selectOption({ label: options.find(x => x.startsWith('PCA'))! });
  await page.getByRole('button', { name: 'Open replay' }).click();
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Step', exact: true }).click();
  await expect(page.getByText('Position 1 · generation 1')).toBeVisible();
  await expect.poll(() => streams).toBe(1);
  await page.getByRole('link', { name: 'Telemetry' }).click();
  await expect(page).toHaveURL(/\/telemetry$/);
  await page.getByRole('link', { name: 'Operations' }).click();
  await expect(page.getByText('Position 1 · generation 1')).toBeVisible();
  expect(streams).toBe(1);
  await page.getByLabel('Replay position').fill('2000000');
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('outside this replay');
  await expect(page.getByText('Position 1 · generation 1')).toBeVisible();
  await page.waitForTimeout(1050); // The engine rate-limits reconstruction attempts to one per second.
  await page.getByLabel('Replay position').fill('54');
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  await expect(page.getByText('Position 54 · generation 2')).toBeVisible();
  await page.getByRole('button', { name: 'Step', exact: true }).click();
  await expect(page.getByText('Position 55 · generation 2')).toBeVisible();
  await page.getByRole('button', { name: 'Resume', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Pause', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Step', exact: true })).toBeEnabled();
  const headers = { Authorization: 'Bearer ' + await credential() };
  const oldSession = (await (await request.get('/api/v1/replay/sessions', { headers })).json()).session.id;
  await model.selectOption({ label: options.find(x => x.startsWith('Robust MAD'))! });
  await page.getByRole('button', { name: 'Switch replay' }).click();
  await expect(page.getByText('Position 0 · generation 1')).toBeVisible();
  const newSession = (await (await request.get('/api/v1/replay/sessions', { headers })).json()).session.id;
  expect(newSession).not.toBe(oldSession);
  expect((await request.get('/api/v1/replay/sessions/' + oldSession, { headers })).status()).toBe(404);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie])).toEqual([0, 0, '']);
  expect(await page.evaluate(async () => (await indexedDB.databases()).length)).toBe(0);
  await page.reload();
  await expect(page.getByLabel('Local bearer credential')).toBeVisible();
  await page.getByLabel('Local bearer credential').fill(await credential());
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByText(/Reattached to the active replay/)).toBeVisible();
  expect(offOrigin).toEqual([]);
  expect(errors).toEqual([]);
});

test('responsive keyboard navigation and saved experiments', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 860 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await connect(page, '/experiments');
  await expect(page.getByRole('table', { name: 'Saved run inventory' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Run details' })).toBeVisible();
  await page.keyboard.press('Tab');
  const focused = await page.evaluate(() => document.activeElement?.matches(':focus-visible'));
  expect(focused).toBe(true);
  for (const [route, title] of [['telemetry', 'Telemetry'], ['incidents', 'Incidents'], ['evaluation', 'Evaluation']]) {
    await page.getByRole('link', { name: title, exact: true }).click();
    await expect(page).toHaveURL(new RegExp('/' + route + '$'));
    await expect(page.getByRole('heading', { name: title, exact: true, level: 1 })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  }
  await expect(page.getByText(/authoritative event accuracy is unavailable/)).toBeVisible();
  await page.getByRole('button', { name: 'Fresh synthetic holdout' }).click();
  await expect(page.getByText(/seed 91027/)).toBeVisible();
});

test('recovers an expired event cursor while preserving actual retained incidents', async ({ page, request }) => {
  let release!: () => void;
  const released = new Promise<void>(resolve => { release = resolve; });
  let streams = 0;
  await page.route('**/events', async route => {
    streams++;
    if (streams === 1) await released;
    await route.continue();
  });
  await connect(page);
  await page.getByRole('combobox', { name: 'Dataset', exact: true }).selectOption('synthetic');
  const model = page.getByRole('combobox', { name: 'Saved detector', exact: true });
  await expect(model.locator('option').first()).not.toHaveText('No saved detector');
  const options = await model.locator('option').allTextContents();
  await model.selectOption({ label: options.find(x => x.startsWith('PCA'))! });
  await page.getByRole('button', { name: 'Open replay' }).click();
  await expect(page.getByRole('button', { name: 'Start', exact: true })).toBeEnabled();
  const headers = { Authorization: 'Bearer ' + await credential(), 'X-Machinarch-Intent': 'control' };
  const state = (await (await request.get('/api/v1/replay/sessions', { headers })).json()).session;
  const path = '/api/v1/replay/sessions/' + state.id;
  expect((await request.post(path + '/control', { headers, data: { action: 'start', speed: 'unpaced' } })).ok()).toBe(true);
  await expect.poll(async () => (await (await request.get(path, { headers })).json()).status).toBe('completed');
  release();
  await expect(page.getByText(/Stream history expired or changed generation/)).toBeVisible();
  await expect(page.getByText('Position 4,800 · generation 1')).toBeVisible();
  const remote = await (await request.get(path + '/incidents', { headers })).json();
  await page.getByRole('link', { name: 'Incidents', exact: true }).click();
  await expect(page.getByText(remote.total_retained + ' / 128')).toBeVisible();
  if (remote.items.length) {
    await page.getByRole('button', { name: 'Export evidence' }).click();
    await expect(page.getByText('Evidence exported')).toBeVisible();
    await expect(page.getByText(/machinarch incident verify/)).toBeVisible();
  }
  expect(streams).toBeGreaterThanOrEqual(2);
});
