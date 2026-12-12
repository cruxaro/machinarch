import { readFile, readdir } from 'node:fs/promises';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';

test('inspect event-time finalized collector data and follow new samples', async ({ page, request }) => {
  const root = join(process.env.M5_E2E_DIRECTORY!, 'credentials');
  const [location] = await readdir(root);
  if (!location) throw new Error('Missing isolated collector test credential');
  const token = (await readFile(join(root, location, 'credential'), 'ascii')).trim();
  const headers = { Authorization: 'Bearer ' + token, 'X-Machinarch-Intent': 'control' };
  const prefix = '/api/v1/intake/devices';
  const device = 'press-fixture';
  const endpoint = `${prefix}/${device}`;
  const first = 1700000000000;
  const profile = { id: device, source: 'synthetic', cadence_ms: 1000, lateness_ms: 1500,
    flatline_after: 2, signals: { tp3: { unit: 'bar', minimum: 0, maximum: 20 } } };
  expect((await request.post(prefix, { headers, data: profile })).status()).toBe(201);
  const rows = [3, 0, 1, 2].map(n => ({ event_id: 'e' + n, event_ms: first + 1000 * n,
    values: { tp3: n === 3 ? null : 8 } }));
  expect((await request.post(endpoint + '/samples', { headers, data: { items: rows } })).ok()).toBe(true);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/telemetry');
  await page.getByLabel('Local bearer credential').fill(token);
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Incoming telemetry' })).toBeVisible();
  await expect(page.getByLabel('Device')).toHaveValue(device);
  const table = page.getByRole('table', { name: 'Finalized incoming telemetry' });
  await expect(table.getByText('Valid · Flatline suspected', { exact: true })).toBeVisible();
  await expect(table.getByText('Missing', { exact: true })).toHaveCount(0);
  await page.getByRole('checkbox', { name: 'Follow samples' }).check();
  const newer = { event_id: 'e7', event_ms: first + 7000, values: { tp3: 99 } };
  const receipt = await request.post(endpoint + '/samples', { headers, data: { items: [newer] } });
  expect(receipt.ok()).toBe(true);
  const update = await receipt.json();
  expect((await request.post(endpoint + '/flush', { headers, data: { expected_revision: update.revision } })).ok()).toBe(true);
  await expect(table.getByText('Missing', { exact: true })).toBeVisible();
  await expect(table.getByText('Out of range', { exact: true })).toBeVisible();
  await expect(table.getByText('Gap · 4 s', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const screenshot = process.env.MACHINARCH_INTAKE_SCREENSHOT;
  if (screenshot) {
    await page.setViewportSize({ width: 1320, height: 1060 });
    await page.screenshot({ path: screenshot, animations: 'disabled' });
  }
});
