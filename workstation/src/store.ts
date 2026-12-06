import {
  ApiError, Client, identity, integer, object, sessionPath, sleep,
} from './api';
import type {
  Control, Dataset, Engine, Frame, Incident, IncidentPage, Model, Receipt, Session, SessionOpen,
} from './api';
import { readEvents, validFrame, validIncident } from './sse';
import type { StreamEvent } from './sse';

export const HISTORY_LIMIT = 2048;
export const UPDATE_INTERVAL = 125;

export class History<T> {
  #values: (T | undefined)[];
  #index = 0;
  #count = 0;
  constructor(readonly size = HISTORY_LIMIT) { this.#values = Array<T | undefined>(size); }
  push(value: T) {
    this.#values[this.#index] = value;
    this.#index = (this.#index + 1) % this.size;
    this.#count = Math.min(this.size, this.#count + 1);
  }
  clear() {
    this.#values = Array<T | undefined>(this.size);
    this.#index = this.#count = 0;
  }
  values(): T[] {
    const start = (this.#index - this.#count + this.size) % this.size;
    return Array.from({ length: this.#count }, (_, i) => this.#values[(start + i) % this.size] as T);
  }
}

type Connection = 'authentication_required' | 'loading' | 'connected' | 'reconnecting' | 'engine_unavailable';

export interface View {
  connection: Connection;
  engine: Engine | null;
  session: Session | null;
  datasets: Dataset[];
  models: Model[];
  loadingInventory: boolean;
  frames: Frame[];
  incidents: Incident[];
  historyBreak: string | null;
  notice: string | null;
  busy: string | null;
  drift: Record<string, unknown> | null;
  streamEvents: number;
  reconnects: number;
}

const initial = (): View => ({
  connection: 'authentication_required', engine: null, session: null, datasets: [], models: [],
  loadingInventory: false, frames: [], incidents: [], historyBreak: null, notice: null, busy: null,
  drift: null, streamEvents: 0, reconnects: 0,
});

function session(data: unknown): Session {
  if (!object(data) || !identity(data.id) || !identity(data.run) || !integer(data.generation) ||
      data.generation < 1 || !integer(data.event_cursor) || !integer(data.position) ||
      !object(data.diagnostics) || (data.frame !== null &&
        (!validFrame(data.frame) || data.frame.session_id !== data.id ||
          data.frame.generation !== data.generation))) throw new ApiError('invalid_response');
  return data as Session;
}

export class Workbench {
  readonly api = new Client();
  #view = initial();
  #snapshot = this.#view;
  #listeners = new Set<() => void>();
  #history = new History<Frame>();
  #incidents = new Map<number, Incident>();
  #timer: ReturnType<typeof setTimeout> | undefined;
  #cursor = 0;
  #sequence = 0;
  #network: AbortController | undefined;
  #authRevision = 0;

  subscribe = (listener: () => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  snapshot = () => this.#snapshot;

  #set(next: Partial<View>, publish = true) {
    this.#view = { ...this.#view, ...next };
    if (publish) this.#publish();
  }

  #publish() {
    clearTimeout(this.#timer);
    this.#timer = undefined;
    this.#snapshot = { ...this.#view, frames: this.#history.values(),
      incidents: [...this.#incidents.values()].sort((a, b) => b.id - a.id) };
    for (const listener of this.#listeners) listener();
  }

  #schedule() {
    this.#timer ??= setTimeout(() => this.#publish(), UPDATE_INTERVAL);
  }

  #stopStream() {
    this.#network?.abort();
    this.#network = undefined;
  }

  lock = (notice?: string) => {
    this.#authRevision++;
    this.#stopStream();
    this.api.clear();
    this.#history.clear();
    this.#incidents.clear();
    this.#cursor = this.#sequence = 0;
    this.#view = { ...initial(), notice: notice ?? null };
    this.#publish();
  };

  report = (failure: unknown) => {
    if (failure instanceof DOMException && failure.name === 'AbortError') return;
    if (failure instanceof ApiError && failure.status === 401) {
      this.lock(failure.message);
    } else {
      this.#set({ notice: failure instanceof ApiError ? failure.message : 'The operation could not be completed.' });
    }
  };

  async authenticate(token: string) {
    this.lock();
    const revision = this.#authRevision;
    this.api.authenticate(token);
    this.#set({ connection: 'loading' });
    try {
      const engine = await this.api.read<Engine>('/api/v1/info');
      if (engine.api_version !== '1.0' || !Array.isArray(engine.channels)) throw new ApiError('incompatible_api');
      const active = await this.api.read<{ session: unknown }>('/api/v1/replay/sessions');
      if (revision !== this.#authRevision) return;
      this.#set({ engine, connection: 'connected', loadingInventory: true });
      if (active.session !== null) {
        const state = session(active.session);
        this.#adopt(state, 'Reattached to the active replay. Earlier browser history is unavailable.');
        this.#startStream(state.id, true);
      }
      await this.inventory(revision);
    } catch (failure) {
      if (revision !== this.#authRevision) return;
      if (this.#view.engine) this.report(failure);
      else {
        this.api.clear();
        const unavailable = failure instanceof ApiError && ['engine_unavailable', 'timeout'].includes(failure.code);
        this.#set({
          connection: unavailable ? 'engine_unavailable' : 'authentication_required',
          notice: failure instanceof ApiError ? failure.message : 'The local connection could not be opened.',
        });
      }
    }
  }

  inventory = async (revision = this.#authRevision) => {
    this.#set({ loadingInventory: true });
    try {
      const datasets = await this.api.read<{ items: Dataset[] }>('/api/v1/datasets');
      const models: Model[] = [];
      for (let offset = 0; offset < 256; offset += 32) {
        const result = await this.api.read<{ items: Model[]; total: number }>('/api/v1/models', { offset, limit: 32 });
        models.push(...result.items);
        if (offset + result.items.length >= result.total || !result.items.length) break;
      }
      if (revision === this.#authRevision) this.#set({ datasets: datasets.items, models });
    } catch (failure) {
      if (revision === this.#authRevision) this.report(failure);
    } finally {
      if (revision === this.#authRevision) this.#set({ loadingInventory: false });
    }
  };

  #adopt(state: Session, historyBreak: string | null) {
    this.#history.clear();
    this.#incidents.clear();
    this.#cursor = state.event_cursor;
    this.#sequence = state.frame?.sequence ?? state.sequence;
    if (state.frame) this.#history.push(state.frame);
    this.#set({ session: state, historyBreak, drift: null });
  }

  async open(selection: SessionOpen) {
    if (this.#view.busy) return;
    const revision = this.#authRevision;
    const previous = this.#view.session;
    this.#set({ busy: previous ? 'Switching saved replay' : 'Opening saved replay', notice: null });
    try {
      if (previous) {
        this.#stopStream();
        try { await this.api.mutate(sessionPath(previous.id), 'DELETE'); }
        catch (failure) {
          if (!(failure instanceof ApiError && failure.status === 404)) throw failure;
        }
        this.#history.clear();
        this.#incidents.clear();
        this.#set({ session: null, historyBreak: null });
      }
      const state = session(await this.api.mutate('/api/v1/replay/sessions', 'POST', selection));
      if (revision !== this.#authRevision) return;
      this.#adopt(state, null);
      this.#startStream(state.id, false);
    } catch (failure) {
      if (revision !== this.#authRevision) return;
      if (this.#view.session && !this.#network) this.#startStream(this.#view.session.id, true);
      this.report(failure);
    } finally {
      if (revision === this.#authRevision) this.#set({ busy: null });
    }
  }

  async control(body: Control) {
    const before = this.#view.session;
    if (!before || this.#view.busy) return;
    const revision = this.#authRevision;
    const reconstruct = body.action === 'seek' || body.action === 'restart';
    this.#set({ busy: reconstruct ? 'Reconstructing replay history' : body.action, notice: null });
    try {
      const state = session(await this.api.mutate(sessionPath(before.id) + '/control', 'POST', body));
      if (revision !== this.#authRevision || this.#view.session?.id !== state.id) return;
      if (before.generation !== state.generation) {
        this.#stopStream();
        this.#adopt(state, 'Replay generation changed. Chart history starts at the new position.');
        this.#startStream(state.id, true);
      } else if (state.generation === this.#view.session.generation) {
        const current = this.#view.session;
        this.#set({ session: state.position < current.position ? { ...current, status: state.status, speed: state.speed } : state });
      }
    } catch (failure) {
      if (revision === this.#authRevision) this.report(failure);
    } finally {
      if (revision === this.#authRevision) this.#set({ busy: null });
    }
  }

  async close() {
    const current = this.#view.session;
    if (!current || this.#view.busy) return;
    this.#stopStream();
    const revision = this.#authRevision;
    this.#set({ busy: 'Closing replay', notice: null });
    try {
      await this.api.mutate(sessionPath(current.id), 'DELETE');
      if (revision === this.#authRevision) this.#lost(null);
    } catch (failure) {
      if (revision !== this.#authRevision) return;
      if (failure instanceof ApiError && failure.status === 404) this.#lost(failure.message);
      else { this.report(failure); this.#startStream(current.id, true); }
    } finally {
      if (revision === this.#authRevision) this.#set({ busy: null });
    }
  }

  async export(incident: Incident, generation: number): Promise<Receipt | undefined> {
    const current = this.#view.session;
    if (!current || generation !== current.generation || this.#view.busy) return;
    this.#set({ busy: 'Exporting local evidence', notice: null });
    const revision = this.#authRevision;
    try {
      const path = sessionPath(current.id) + '/incidents/' + incident.id + '/export?generation=' + generation;
      return await this.api.mutate<Receipt>(path, 'POST');
    } catch (failure) {
      if (revision === this.#authRevision) this.report(failure);
    } finally {
      if (revision === this.#authRevision) this.#set({ busy: null });
    }
  }

  async #refreshIncidents(state: Session, signal: AbortSignal) {
    const entries: Incident[] = [];
    for (let offset = 0; offset < 128; offset += 32) {
      const page = await this.api.read<IncidentPage>(sessionPath(state.id) + '/incidents', { offset, limit: 32 }, signal);
      if (page.generation !== state.generation) throw new ApiError('resync_required', 409);
      if (!page.items.every(validIncident)) throw new ApiError('invalid_response');
      entries.push(...page.items);
      if (offset + page.items.length >= page.total_retained || !page.items.length) break;
    }
    if (!signal.aborted && this.#view.session?.id === state.id && this.#view.session.generation === state.generation) {
      this.#incidents = new Map(entries.map(item => [item.id, item]));
      this.#publish();
    }
  }

  #lost(notice: string | null) {
    this.#stopStream();
    this.#history.clear();
    this.#incidents.clear();
    this.#set({ session: null, historyBreak: null, notice, connection: 'connected', drift: null });
  }

  #startStream(id: string, reconcile: boolean) {
    this.#stopStream();
    const task = new AbortController();
    this.#network = task;
    void this.#consume(id, task.signal, reconcile);
    void this.#diagnostics(id, task.signal);
  }

  #accept(item: StreamEvent, id: string) {
    const current = this.#view.session;
    const data = item.envelope.data;
    if (item.envelope.session_id !== id || current?.id !== id) return;
    if (item.id !== null) {
      if (item.id <= this.#cursor) return;
      if (item.id !== this.#cursor + 1) throw new ApiError('resync_required', 409);
      this.#cursor = item.id;
    }
    if (item.envelope.type === 'error' && data.code === 'resync_required') throw new ApiError('resync_required', 409);
    const generation = data.generation;
    if (integer(generation) && generation !== current.generation) {
      if (generation > current.generation) throw new ApiError('resync_required', 409);
      return;
    }
    this.#set({ streamEvents: this.#view.streamEvents + 1 }, false);
    switch (item.envelope.type) {
      case 'session_status':
        this.#set({ session: { ...current, status: data.status as Session['status'],
          speed: data.speed as Session['speed'], position: data.position as number } }, false);
        break;
      case 'telemetry':
        if (validFrame(data) && data.sequence > this.#sequence) {
          this.#history.push(data);
          this.#sequence = data.sequence;
          this.#set({ session: { ...current, position: data.position, frame: data,
            clock_s: data.clock_s, sequence: data.sequence } }, false);
        }
        break;
      case 'incident':
      case 'incident_finalized':
        if (validIncident(data)) {
          this.#incidents.set(data.id, data);
          if (this.#incidents.size > 128) {
            const oldest = this.#incidents.keys().next().value;
            if (oldest !== undefined) this.#incidents.delete(oldest);
          }
        }
        break;
      case 'drift':
        this.#set({ drift: data }, false);
        break;
      case 'error':
        this.#set({ notice: 'Replay reported ' + String(data.code).replaceAll('_', ' ') + '.' }, false);
        break;
      case 'replay_completion':
        this.#set({ session: { ...current, status: 'completed' } }, false);
        break;
    }
    this.#schedule();
  }

  async #diagnostics(id: string, signal: AbortSignal) {
    while (!signal.aborted) {
      try {
        await sleep(4000, signal);
        const remote = session(await this.api.read(sessionPath(id), undefined, signal));
        const current = this.#view.session;
        if (!signal.aborted && current?.id === id && remote.generation === current.generation) {
          this.#set({ session: { ...current, diagnostics: remote.diagnostics } }, false);
          this.#schedule();
        }
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) { this.lock(failure.message); return; }
      }
    }
  }

  async #consume(id: string, signal: AbortSignal, reconcile: boolean) {
    let wait = 300;
    let needsSnapshot = false;
    while (!signal.aborted) {
      try {
        if (needsSnapshot) {
          const state = session(await this.api.read(sessionPath(id), undefined, signal));
          if (signal.aborted) return;
          this.#adopt(state, 'Stream history expired or changed generation. Earlier chart observations are unavailable.');
          needsSnapshot = false;
          reconcile = true;
        }
        if (reconcile && this.#view.session) {
          await this.#refreshIncidents(this.#view.session, signal);
          reconcile = false;
        }
        const source = await this.api.events(id, this.#cursor, signal);
        this.#set({ connection: 'connected' });
        await readEvents(source, item => {
          if (!signal.aborted) { this.#accept(item, id); wait = 300; }
        }, signal);
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError) {
          if (failure.status === 401) { this.lock(failure.message); return; }
          if (failure.status === 404) { this.#lost(failure.message); return; }
          if (failure.code === 'resync_required' || failure.code === 'invalid_response') needsSnapshot = true;
        } else if (failure instanceof SyntaxError || failure instanceof TypeError) {
          needsSnapshot = true;
        }
      }
      if (signal.aborted) return;
      this.#set({ connection: 'reconnecting', reconnects: this.#view.reconnects + 1 });
      try { await sleep(wait, signal); } catch { return; }
      wait = Math.min(4000, wait * 2);
    }
  }
}

export const workbench = new Workbench();
