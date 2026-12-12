import { useMemo, useState } from 'react';
import type { Receipt } from './api';
import { Reviews } from './Reviews';
import { Charts } from './Charts';
import { fromFrame } from './chart-data';
import { clockText, detectorName, displayName, number, short } from './format';
import { Attribution } from './Operations';
import { workbench } from './store';
import { Empty, PageTitle, Panel, Table, Values, useWorkbench } from './ui';

export default function Incidents() {
  const { session, incidents, frames, busy, engine } = useWorkbench();
  const [selection, select] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<{ key: string; data: Receipt } | null>(null);
  const [reviewBundle, setReviewBundle] = useState<string | null>(null);
  const generation = session?.generation;
  const current = incidents.find(item => selection === session?.id + ':' + generation + ':' + item.id) ?? incidents[0];
  const key = session?.id + ':' + generation + ':' + current?.id;
  const filtered = useMemo(() => current ? frames.filter(frame => frame.clock_s >= current.start - 120 &&
    frame.clock_s <= current.end + 120) : [], [frames, current]);
  const channels = useMemo(() => engine?.channels.filter(channel => ['tp3', 'motor_current'].includes(channel.name)) ?? [], [engine]);
  const rows = useMemo(() => filtered.map(fromFrame), [filtered]);
  const frame = filtered.find(item => item.session_id === session?.id && item.generation === generation &&
    item.clock_s === current?.start && item.source_row === current?.first_row) ?? null;
  const synthetic = session?.dataset === 'synthetic';

  return <main id="main">
    <PageTitle title="Incidents" detail="Investigate live incidents and review saved evidence bundles">
      <span className="tag">{generation ? 'Generation ' + generation : 'No active replay'}</span>
    </PageTitle>
    {session && <div className="incident-grid">
      <Panel title="Retained incidents" extra={<span className="mono count">{incidents.length} / 128</span>}>
        {incidents.length ? <Table label="Retained replay incidents" headers={['Incident', 'State', 'Confirmed', 'Observed end']}>
          {incidents.map(item => <tr key={item.id} className={item.id === current?.id ? 'selected' : undefined}>
            <td><button className="table-link mono" aria-pressed={item.id === current?.id} onClick={() => select(session?.id + ':' + generation + ':' + item.id)}>#{item.id}</button></td>
            <td><span className={'tag ' + (item.state === 'confirmed' ? 'fault' : item.state === 'closing' ? 'warn' : '')}>{displayName(item.state)}</span></td>
            <td className="mono">{clockText(item.start, synthetic)}</td>
            <td className="mono">{clockText(item.end, synthetic)}</td>
          </tr>)}
        </Table> : <Empty>{session ? 'No incidents have been retained in this replay generation.' : 'Open a recorded replay in Operations to inspect its incidents.'}</Empty>}
        <p className="note">The engine retains up to 128 incidents per generation. Earlier incidents may have aged out.</p>
      </Panel>
      <Panel title="Incident evidence" extra={current && <span className="mono count">#{current.id}</span>}>
        {current && session ? <>
          <Values data={{
            state: current.state, generation, confirmation_clock: clockText(current.start, synthetic),
            observed_end: clockText(current.end, synthetic), detector: detectorName(session.detector),
            model: short(session.run), frozen_threshold: frame?.threshold,
            source_rows: current.first_row + ' to ' + current.last_row, confirmation_regime: frame?.regime,
            quality: frame ? (frame.measurement_reason ?? (frame.flatline_mask ? 'Flatline suspected' : 'Usable readings')) : null,
          }} />
          {!frame && <p className="note">The confirmation observation is outside retained browser history.</p>}
          <div className="panel-actions">
            <button className="primary" disabled={Boolean(busy)} onClick={() => { void workbench.export(current, session.generation).then(data => {
              if (data) { setReceipt({ key, data }); setReviewBundle(data.bundle); }
            }); }}>Export evidence</button>
            {busy && <span role="status">{busy}</span>}
          </div>
          <p className="note">The engine writes the verified bundle locally. Export is limited to 512 rows and 1 MiB.</p>
          {receipt?.key === key && <div className="receipt" role="status">
            <strong>Evidence exported</strong><p className="mono">{receipt.data.bundle}</p>
            <p>{number(receipt.data.rows, 0)} rows · format {receipt.data.version}</p>
            <a href="#saved-reviews">Open saved review</a>
            <code>machinarch incident verify artifacts/streaming/exports/{receipt.data.bundle}</code>
            <p className="note">Use your configured work directory if it differs from the default.</p>
          </div>}
        </> : <Empty>Select a confirmed, closing or finalized incident.</Empty>}
      </Panel>
    </div>}
    <Reviews key={reviewBundle ?? 'inventory'} initialBundle={reviewBundle} />
    {current && (rows.length ? <Charts key={key} scoring rows={rows} channels={channels} incidents={[current]} />
      : <p className="notice">This interval is outside retained browser history. The local evidence export can reconstruct the selected incident.</p>)}
    {current && <Attribution frame={frame} />}
  </main>;
}
