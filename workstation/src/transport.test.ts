import { afterEach, describe, expect, it, vi } from 'vitest';
import { Client } from './api';
import { Parser, readEvents, validFrame } from './sse';
import type { StreamEvent } from './sse';
import { History } from './store';
import { chartSlots, reduceRows } from './chart-data';
import type { ChartRow } from './chart-data';
import { clockText, number } from './format';

const ID = '1'.repeat(32);
const encode = new TextEncoder();
const eventText = (type: string, data: object, id?: number, version = 1) =>
  (id ? 'id: ' + id + '\r\n' : '') + 'event: ' + type + '\r\ndata: ' +
  JSON.stringify({ version, session_id: ID, type, data }) + '\r\n\r\n';

afterEach(() => vi.unstubAllGlobals());

describe('authenticated established API', () => {
  it('sets precise headers, coalesces reads and keeps the credential out of the URL', async () => {
    const fetchMock = vi.fn<(url: string, options: RequestInit) => Promise<Response>>(async () => new Response('{}'));
    vi.stubGlobal('fetch', fetchMock);
    const client = new Client();
    client.authenticate('private-fixture-credential');
    await Promise.all([client.read('/api/v1/info'), client.read('/api/v1/info')]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await client.mutate('/api/v1/replay/sessions', 'POST', { dataset: 'synthetic' });
    const read = fetchMock.mock.calls[0]!, write = fetchMock.mock.calls[1]!;
    expect(read[0]).toBe('/api/v1/info');
    expect(new Headers(read[1].headers).get('Authorization')).toBe('Bearer private-fixture-credential');
    expect(new Headers(write[1].headers).get('X-Machinarch-Intent')).toBe('control');
    expect(write[1].redirect).toBe('error');
    client.clear();
    await expect(client.read('/api/v1/info')).rejects.toMatchObject({ status: 401 });
  });

  it('reports stable service errors and rejects non-API targets', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"error":{"code":"seek_out_of_bounds"}}', { status: 422 })));
    const client = new Client();
    client.authenticate('private-fixture-credential');
    await expect(client.mutate('/api/v1/replay/sessions/' + ID + '/control', 'POST'))
      .rejects.toMatchObject({ code: 'seek_out_of_bounds', status: 422 });
    expect(() => client.read('https://example.com/')).toThrow();
  });

  it('uses authenticated cursor-based SSE and surfaces cursor expiry', async () => {
    const fetchMock = vi.fn<(url: string, options: RequestInit) => Promise<Response>>(async () =>
      new Response('{"error":{"code":"resync_required"}}', { status: 409 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = new Client();
    client.authenticate('private-fixture-credential');
    await expect(client.events(ID, 492, new AbortController().signal))
      .rejects.toMatchObject({ code: 'resync_required', status: 409 });
    const headers = new Headers(fetchMock.mock.calls[0]![1].headers);
    expect(headers.get('Last-Event-ID')).toBe('492');
    expect(headers.get('Authorization')).toBe('Bearer private-fixture-credential');
  });
});

describe('incremental SSE', () => {
  it('reconstructs byte-fragmented UTF-8, CRLF and multiple typed records', () => {
    const parser = new Parser();
    const received: StreamEvent[] = [];
    const status = eventText('session_status', { generation: 1, position: 4, speed: '1x', status: 'paused', note: 'válvula' }, 7);
    const heartbeat = eventText('heartbeat', {});
    for (const byte of encode.encode(status + heartbeat)) parser.push(Uint8Array.of(byte), item => received.push(item));
    expect(received.map(x => x.id)).toEqual([7, null]);
    expect(received[0]?.envelope.data.note).toBe('válvula');
  });

  it('rejects unknown versions, invalid incidents and oversized partial events', () => {
    expect(() => new Parser().push(encode.encode(eventText('heartbeat', {}, undefined, 2)), () => {})).toThrow();
    expect(() => new Parser().push(encode.encode(eventText('incident', { generation: 1 }, 7)), () => {})).toThrow();
    expect(() => new Parser().push(encode.encode('x'.repeat(33_000)), () => {})).toThrow();
  });

  it('cancels the underlying reader when leaving a session', async () => {
    const controller = new AbortController();
    const cancel = vi.fn();
    const source = new ReadableStream<Uint8Array>({ cancel });
    const done = readEvents(source, vi.fn(), controller.signal);
    controller.abort();
    await done;
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(source.locked).toBe(false);
  });

  it('requires explicit null-score reason and rejects malformed frames', () => {
    const raw = {
      session_id: ID, model_run: ID, sequence: 1, position: 1, generation: 1,
      clock_s: 1583020800, source_row: 99, flatline_mask: 0,
      source_timestamp: '2020-03-01 00:00:00', clock_basis: 'source_local',
      regime: 'loaded', detector: 'pca', model_artifact_sha256: 'a'.repeat(64),
      incident_state: 'unscorable', gap: false, acquisition_clock_regression: false,
      delta_seconds: null, score: null, threshold: 1, score_unavailable_reason: 'warmup',
      measurement_reason: null, feature_reason: 'warmup', measurements: { tp3: null },
      quality_codes: { tp3: 1 }, attribution: null,
    };
    expect(validFrame(raw)).toBe(true);
    expect(validFrame({ ...raw, score_unavailable_reason: null })).toBe(false);
    expect(validFrame({ ...raw, quality_codes: { tp3: 7 } })).toBe(false);
    expect(validFrame({ ...raw, score: 0 })).toBe(false);
  });
});

describe('bounded presentation', () => {
  it('evicts old history and formats source clocks independently of the browser', () => {
    const history = new History<number>(3);
    for (let i = 0; i < 8; i++) history.push(i);
    expect(history.values()).toEqual([5, 6, 7]);
    history.clear();
    expect(history.values()).toEqual([]);
    expect(clockText(1583020800)).toBe('2020-03-01 00:00:00');
    expect(clockText(1583020800, true)).toBe('2020-03-01 00:00:00Z');
    expect(number(null)).toBe('Unavailable');
    expect(number(0)).toBe('0');
  });

  it('preserves extremes, null boundaries, gaps and crossings during reduction', () => {
    const rows: ChartRow[] = Array.from({ length: 800 }, (_, i) => ({
      position: i, clock: i * 10, label: String(i), gap: i === 260, flag: i === 283,
      regime: 'loaded', score: i === 211 ? 5 : 0, threshold: 1,
      signals: { tp3: i === 283 ? null : i === 350 ? 1000 : 0 }, codes: {},
    }));
    const reduced = reduceRows(rows, ['tp3'], 64);
    expect(reduced.length).toBeLessThan(160);
    expect(reduced.map(x => x.position)).toEqual(expect.arrayContaining([210, 211, 212, 259, 260, 282, 283, 284, 350]));
    expect(chartSlots(reduced)).toContain(null);
  });
});
