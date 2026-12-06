import { ApiError, finite, identity, integer, object } from './api';
import type { EventEnvelope, Frame, Incident } from './api';

const TYPES = new Set([
  'session_status', 'telemetry', 'anomaly_score', 'incident', 'incident_finalized',
  'data_quality', 'drift', 'replay_completion', 'error', 'heartbeat',
]);
export const STATUSES = new Set(['paused', 'running', 'seeking', 'completed', 'stopped', 'degraded']);
export const SPEEDS = new Set(['1x', '10x', '100x', 'unpaced']);
const REGIMES = new Set(['loaded', 'off_or_offloaded', 'transition', 'unknown']);
const DETECTORS = new Set(['mad', 'ewma', 'pca', 'isolation-forest', 'tcn-autoencoder']);
const ALARMS = new Set(['normal', 'candidate', 'confirmed', 'closing', 'finalized', 'unscorable']);
const nullableNumber = (x: unknown) => x === null || finite(x);
const nullableText = (x: unknown) => x === null || (typeof x === 'string' && x.length <= 128);
const readings = (input: unknown, missing: boolean) => object(input) &&
  Object.keys(input).length <= 40 && Object.values(input).every(x => (missing && x === null) || finite(x));

export function validFrame(data: unknown): data is Frame {
  return object(data) && identity(data.session_id) && identity(data.model_run) &&
    integer(data.sequence) && integer(data.position) && integer(data.generation) &&
    integer(data.clock_s) && integer(data.source_row) && integer(data.flatline_mask) &&
    typeof data.source_timestamp === 'string' && data.source_timestamp.length <= 64 &&
    (data.clock_basis === 'source_local' || data.clock_basis === 'synthetic_utc') &&
    typeof data.regime === 'string' && REGIMES.has(data.regime) &&
    typeof data.detector === 'string' && DETECTORS.has(data.detector) &&
    typeof data.model_artifact_sha256 === 'string' && /^[0-9a-f]{64}$/.test(data.model_artifact_sha256) &&
    typeof data.incident_state === 'string' && ALARMS.has(data.incident_state) &&
    typeof data.gap === 'boolean' && typeof data.acquisition_clock_regression === 'boolean' &&
    nullableNumber(data.delta_seconds) && nullableNumber(data.score) && nullableNumber(data.threshold) &&
    nullableText(data.score_unavailable_reason) && ((data.score === null) === (data.score_unavailable_reason !== null)) &&
    nullableText(data.measurement_reason) && nullableText(data.feature_reason) &&
    readings(data.measurements, true) && object(data.quality_codes) &&
    Object.keys(data.quality_codes).length <= 15 &&
    Object.values(data.quality_codes).every(x => integer(x) && x >= 0 && x <= 5) &&
    (data.attribution === null || readings(data.attribution, false));
}

export function validIncident(data: unknown): data is Incident {
  return object(data) && integer(data.id) && data.id > 0 && integer(data.segment) &&
    integer(data.first_row) && integer(data.last_row) && integer(data.start) && integer(data.end) &&
    data.start <= data.end && ['confirmed', 'closing', 'finalized'].includes(String(data.state));
}

export interface StreamEvent {
  id: number | null;
  envelope: EventEnvelope;
}

export function envelope(event: string, raw: string, id: number | null): StreamEvent {
  const value: unknown = JSON.parse(raw);
  if (!object(value) || value.version !== 1 || !identity(value.session_id) ||
      value.type !== event || !TYPES.has(event) || !object(value.data) ||
      (id === null && event !== 'heartbeat' && event !== 'error')) throw new ApiError('invalid_response');
  const data: Record<string, unknown> = value.data;
  if ((event === 'incident' || event === 'incident_finalized') &&
      (!integer(value.data.generation) || !validIncident(value.data))) throw new ApiError('invalid_response');
  if (event === 'session_status' && (!integer(data.generation) || !integer(data.position) ||
      !STATUSES.has(String(data.status)) || !SPEEDS.has(String(data.speed)))) throw new ApiError('invalid_response');
  if (event === 'error' && (typeof data.code !== 'string' || !/^[a-z_]{1,64}$/.test(data.code))) throw new ApiError('invalid_response');
  if (event === 'telemetry' && (!validFrame(value.data) || value.data.session_id !== value.session_id)) throw new ApiError('invalid_response');
  return { id, envelope: value as EventEnvelope };
}

const MAX_EVENT = 32_768;

export class Parser {
  #decoder = new TextDecoder('utf-8', { fatal: true });
  #pending = '';
  #data: string[] = [];
  #event = '';
  #id: number | null = null;
  #size = 0;

  push(bytes: Uint8Array, receive: (event: StreamEvent) => void) {
    this.#pending += this.#decoder.decode(bytes, { stream: true });
    let start = 0;
    for (let i = 0; i < this.#pending.length; i++) {
      const char = this.#pending[i];
      if (char !== '\r' && char !== '\n') continue;
      if (char === '\r' && i === this.#pending.length - 1) break;
      this.#line(this.#pending.slice(start, i), receive);
      if (char === '\r' && this.#pending[i + 1] === '\n') i++;
      start = i + 1;
    }
    this.#pending = this.#pending.slice(start);
    if (this.#pending.length + this.#size > MAX_EVENT) throw new ApiError('invalid_response');
  }

  #line(line: string, receive: (event: StreamEvent) => void) {
    this.#size += line.length + 1;
    if (this.#size > MAX_EVENT) throw new ApiError('invalid_response');
    if (line === '') {
      if (this.#data.length) receive(envelope(this.#event, this.#data.join('\n'), this.#id));
      this.#data = [];
      this.#event = '';
      this.#id = null;
      this.#size = 0;
      return;
    }
    const colon = line.indexOf(':');
    if (colon < 1) return;
    const name = line.slice(0, colon);
    const value = line.slice(colon + 1).replace(/^ /, '');
    if (name === 'event') this.#event = value;
    else if (name === 'data') this.#data.push(value);
    else if (name === 'id') {
      if (!/^[1-9]\d{0,11}$/.test(value)) throw new ApiError('invalid_response');
      this.#id = Number(value);
    }
  }
}

export async function readEvents(
  source: ReadableStream<Uint8Array>, receive: (event: StreamEvent) => void, signal: AbortSignal,
) {
  const reader = source.getReader();
  const parser = new Parser();
  const cancel = () => { void reader.cancel().catch(() => undefined); };
  signal.addEventListener('abort', cancel, { once: true });
  try {
    while (!signal.aborted) {
      const timer = setTimeout(cancel, 24_000);
      let item: ReadableStreamReadResult<Uint8Array>;
      try { item = await reader.read(); } finally { clearTimeout(timer); }
      if (item.done) break;
      parser.push(item.value, receive);
    }
  } finally {
    signal.removeEventListener('abort', cancel);
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
