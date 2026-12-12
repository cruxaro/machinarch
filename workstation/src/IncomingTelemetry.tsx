import { useEffect, useMemo, useState } from 'react';
import type { components } from './api.generated';
import type { ChartRow } from './chart-data';
import { Charts } from './Charts';
import { displayName, number } from './format';
import { workbench } from './store';
import { Empty, Panel, Table, Values, useWorkbench } from './ui';

type DevicePage = components['schemas']['DevicePage'];
type History = components['schemas']['History'];

function clock(ms: number | null | undefined) {
  return ms == null ? 'Unavailable' : new Date(ms).toISOString();
}

export function IncomingTelemetry() {
  const state = useWorkbench();
  const [selected, select] = useState('');
  const [channel, chooseChannel] = useState('');
  const [inventory, setInventory] = useState<DevicePage | null>(null);
  const [history, setHistory] = useState<History | null>(null);
  const [failure, setFailure] = useState('');
  const [follow, setFollow] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let refreshing = false;
    async function poll() {
      if (refreshing || abort.signal.aborted) return;
      refreshing = true;
      try {
        const devices = await workbench.api.read<DevicePage>('/api/v1/intake/devices', undefined, abort.signal);
        const active = devices.items.find(item => item.profile.id === selected) ?? devices.items[0];
        if (abort.signal.aborted) return;
        setInventory(devices);
        if (!active) {
          setHistory(null);
          return;
        }
        const data = await workbench.api.read<History>(
          '/api/v1/intake/devices/' + encodeURIComponent(active.profile.id) + '/samples',
          { limit: 48 }, abort.signal,
        );
        if (abort.signal.aborted) return;
        setHistory(data);
        setFailure('');
      } catch (error) {
        if (!abort.signal.aborted) {
          workbench.report(error);
          setFailure('Incoming telemetry could not be refreshed.');
        }
      } finally {
        refreshing = false;
        if (follow && !abort.signal.aborted) timer = setTimeout(() => void poll(), 2000);
      }
    }
    void poll();
    return () => { if (timer) clearTimeout(timer); abort.abort(); };
  }, [selected, refresh, follow]);

  const active = history?.device;
  const channelNames = Object.keys(active?.profile.signals ?? {});
  const picked = channelNames.includes(channel) ? channel : channelNames[0] ?? "";
  const definitions = useMemo(() => state.engine?.channels.filter(item => item.name === picked) ?? [], [picked, state.engine]);
  const rows: ChartRow[] = useMemo(() => (history?.items ?? []).map(item => {
    const reading = item.readings[picked];
    return {
      position: item.event_ms, clock: item.event_ms / 1000, label: clock(item.event_ms).slice(0, 19).replace("T", " "),
      gap: item.gap_ms != null, flag: Boolean(reading && (reading.status !== 'valid' || reading.flatline)),
      regime: 'unknown', signals: { [picked]: reading?.value ?? null }, codes: {},
      score: null, threshold: null,
    };
  }), [history, picked]);

  return <div className="stack">
    <Panel title="Incoming telemetry" extra={<div className="panel-actions">
      <button type="button" onClick={() => setRefresh(value => value + 1)}>Refresh</button>
      <label><input type="checkbox" checked={follow} onChange={e => setFollow(e.currentTarget.checked)} /> Follow samples</label>
    </div>}>
      {failure && <p role="alert">{failure}</p>}
      {inventory == null ? <Empty>Checking the local collector inventory.</Empty>
        : !inventory.items.length ? <Empty>No collectors are registered. Send the synthetic collector example or register a local device through the intake API.</Empty>
        : <>
          <div className="query-row">
            <label>Device<select value={selected || active?.profile.id || inventory.items[0]?.profile.id || ''}
              onChange={e => select(e.currentTarget.value)}>
              {inventory.items.map(item => <option key={item.profile.id} value={item.profile.id}>{item.profile.id}</option>)}
            </select></label>
            {active && <label>Signal<select value={picked} onChange={e => chooseChannel(e.currentTarget.value)}>
              {channelNames.map(name => <option key={name} value={name}>{name} [{active.profile.signals[name]?.unit ?? ""}]</option>)}
            </select></label>}
          </div>
          {active && <Values data={{
            source: active.profile.source === 'synthetic' ? 'Synthetic collector' : 'Operator collector',
            finalized_samples: active.finalized, pending_reorder: active.pending,
            watermark_utc: clock(active.watermark_ms), last_finalized_utc: clock(active.last_ms),
          }} />}
        </>}
      <p className="note">Shows up to 48 finalized observations in UTC. Incoming samples are checked for data quality before inclusion.</p>
    </Panel>
    {rows.length > 1 && <Charts key={(active?.profile.id ?? "") + picked} rows={rows} channels={definitions} />}
    {history && history.items.length > 0 && <Panel title="Finalized samples">
      <Table label="Finalized incoming telemetry" headers={['Event time UTC', 'Observed interval', 'Reading', 'Quality']}>
        {[...history.items].reverse().map(item => {
          const reading = item.readings[picked];
          return <tr key={item.event_id}>
            <td className="mono">{clock(item.event_ms)}</td>
            <td>{item.gap_ms == null ? 'Within cadence' : `Gap · ${item.gap_ms / 1000} s`}</td>
            <td className="mono">{number(reading?.value)}</td>
            <td>{reading ? displayName(reading.status) : 'Unavailable'}{reading?.flatline ? ' · Flatline suspected' : ''}</td>
          </tr>;
        })}
      </Table>
    </Panel>}
  </div>;
}
