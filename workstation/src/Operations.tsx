import { useMemo, useState } from 'react';
import { identity, object } from './api';
import type { Control, Frame, Session, SessionOpen } from './api';
import { Charts } from './Charts';
import { fromFrame } from './chart-data';
import { clockLabel, detectorName, dict, displayName, number, short } from './format';
import { workbench } from './store';
import { Empty, PageTitle, Panel, Table, Values, useWorkbench } from './ui';

const CHART_KEYS = ['tp3', 'oil_temperature', 'motor_current', 'comp', 'dv_electric'];
const SPEEDS: Session['speed'][] = ['1x', '10x', '100x', 'unpaced'];
type Action = Control['action'];

export function Attribution({ frame }: { frame: Frame | null }) {
  const strongest = Object.entries(frame?.attribution ?? {}).sort((a, b) => b[1] - a[1]).slice(0, 6);
  return <Panel title="Attribution" extra={frame && <span className="count mono">{detectorName(frame.detector)}</span>}>
    {strongest.length ? <>
      <Table label="Largest feature contributions" headers={['Feature', 'Contribution']}>
        {strongest.map(([key, x]) => <tr key={key}><td>{displayName(key)}</td><td className="mono">{number(x, 5)}</td></tr>)}
      </Table>
      <p className="note">Detector contributions describe the score. They do not establish causality.</p>
    </> : <Empty>{frame?.detector === 'isolation-forest' ? 'Attribution is unavailable for Isolation Forest.' : 'No attribution is available for this observation.'}</Empty>}
  </Panel>;
}

function Drift({ data }: { data: unknown }) {
  const profiles = dict(dict(data).by_regime);
  return <Panel title="Drift diagnostics" extra={<span className="count">Advisory</span>}>
    {Object.keys(profiles).length ? <Table label="Train-referenced drift" headers={['Regime', 'TP3', 'Oil', 'Current', 'Score']}>
      {Object.entries(profiles).map(([key, profile]) => {
        const input = dict(dict(profile).inputs);
        return <tr key={key}><td>{displayName(key)}</td>{[input.tp3, input.oil_temperature,
          input.motor_current, dict(profile).score].map((item, index) =>
          <td className="mono" key={index}>{number(dict(item).psi, 2)}{dict(item).freshness === 'outside_window' && <small> · Stale</small>}</td>)}</tr>;
      })}
    </Table> : <Empty>PSI appears when the replay has enough comparable observations in a supported regime.</Empty>}
    <p className="note">Each PSI compares recent input or score distributions with training data for the same regime.</p>
  </Panel>;
}

function ReplayQuality({ report }: { report: unknown }) {
  const window = dict(report);
  const rows = Number(window.observed_rows ?? 0);
  const channels = dict(window.channels);
  return <Panel title="Recent replay quality">
    {rows > 0 ? <>
      <Values data={{ observed_rows: rows, scored_rows: window.scored_rows,
        unscored_rows: window.unscored_rows, gap_boundaries: window.gap_boundaries }} />
      <details><summary>Channel coverage</summary>
        <Table label="Channel quality counts in the current replay window"
          headers={['Signal', 'Valid', 'Missing', 'Invalid', 'Unreported']}>
          {Object.entries(channels).map(([name, report]) => {
            const channel = dict(report);
            return <tr key={name}><td>{displayName(name)}</td>
              <td>{number(channel.valid_rows, 0)}</td><td>{number(channel.missing_rows, 0)}</td>
              <td>{number(channel.invalid_rows, 0)}</td><td>{number(channel.unreported_rows, 0)}</td></tr>;
          })}
        </Table>
      </details>
      <p className="note">Counts use the most recent {rows} attempted observations in this generation.</p>
    </> : <Empty>Coverage appears after the first observed frame.</Empty>}
  </Panel>;
}

export default function Operations() {
  const state = useWorkbench();
  const active = state.session;
  const sampledQuality = dict(state.drift?.quality_window);
  const liveQuality = Number(sampledQuality.last_position ?? -1) >
    Number(active?.quality_window?.last_position ?? -1) ? sampledQuality : active?.quality_window;
  const [selectedDataset, setDataset] = useState<SessionOpen['dataset'] | null>(null);
  const [modelKey, setModel] = useState('');
  const [device, setDevice] = useState<SessionOpen['device']>(active?.device ?? 'cpu');
  const [partition, setPartition] = useState<SessionOpen['partition']>(active?.partition ?? 'test');
  const [speed, setSpeed] = useState<Session['speed']>(active?.speed ?? '100x');
  const [gap, setGap] = useState<SessionOpen['gap_policy']>(active?.gap_policy ?? 'preserve');
  const [seek, setSeek] = useState('');
  const [selected, choose] = useState<{ generation: number; position: number } | null>(null);
  const dataset = selectedDataset ?? active?.dataset ?? (state.datasets.some(x => x.id === 'metropt3' && x.available) ? 'metropt3' : 'synthetic');
  const available = state.datasets.find(item => item.id === dataset);
  const models = state.models.filter(model => model.dataset === dataset);
  const resolved = models.find(model => model.id + '/' + model.detector === modelKey)
    ?? models.find(model => model.id === active?.run && model.detector === active.detector)
    ?? models.find(model => model.seed === 1749 && model.detector === 'tcn-autoencoder')
    ?? models.find(model => model.detector === 'pca')
    ?? models[0];
  const channels = useMemo(() => CHART_KEYS.flatMap(key => state.engine?.channels.find(c => c.name === key) ?? []), [state.engine]);
  const rows = useMemo(() => state.frames.map(fromFrame), [state.frames]);
  const last = active?.frame ?? state.frames.at(-1) ?? null;
  const frame = selected?.generation === active?.generation
    ? state.frames.find(item => item.position === selected?.position) ?? last : last;
  const diagnostics = dict(active?.diagnostics);
  const controlsDisabled = !active || Boolean(state.busy) || state.connection !== 'connected';
  const canRun = active?.status === 'paused';
  const control = (action: Action) => workbench.control({ action, speed: action === 'seek' ? undefined : speed });
  const pending = !active || active.run !== resolved?.id || active.detector !== resolved.detector ||
    active.dataset !== dataset || active.partition !== partition || active.device !== device || active.gap_policy !== gap;

  return <main id="main">
    <PageTitle title="Operations" detail="Recorded replay, detector scores and source measurements">
      <span className={'tag ' + (dataset === 'synthetic' ? 'warn' : '')}>{dataset === 'synthetic' ? 'Synthetic process' : 'MetroPT-3 source-local'}</span>
    </PageTitle>
    <Panel title="Replay setup" extra={active && <button className="compact" disabled={Boolean(state.busy)} onClick={() => void workbench.close()}>Close session</button>}>
      <div className="setup-grid">
        <label>Dataset<select value={dataset} disabled={Boolean(state.busy)} onChange={event => {
          setDataset(event.currentTarget.value as SessionOpen['dataset']); setModel(''); setDevice('cpu');
        }}><option value="metropt3">MetroPT-3</option><option value="synthetic">Synthetic process</option></select></label>
        <label>Saved detector<select value={resolved ? resolved.id + '/' + resolved.detector : ''} disabled={!models.length || Boolean(state.busy)}
          onChange={event => { setModel(event.currentTarget.value); setDevice('cpu'); }}>
          {!models.length && <option value="">No saved detector</option>}
          {models.map(model => <option key={model.id + model.detector} value={model.id + '/' + model.detector}>
            {detectorName(model.detector)}{model.seed !== null ? ' · seed ' + model.seed : ''}
            {models.filter(other => other.detector === model.detector && other.seed === model.seed).length > 1
              ? ' · ' + short(model.id).slice(0, 8) : ''}
          </option>)}
        </select></label>
        <label>Partition<select value={partition} disabled={Boolean(state.busy)} onChange={e => setPartition(e.currentTarget.value as SessionOpen['partition'])}>
          <option value="test">Test</option><option value="train">Training</option><option value="validation">Validation</option>
        </select></label>
        <label>Device<select value={device} disabled={Boolean(state.busy)} onChange={e => setDevice(e.currentTarget.value as SessionOpen['device'])}>
          <option value="cpu">CPU</option>{resolved?.detector === 'tcn-autoencoder' &&
            state.engine?.devices.includes('mps') && <option value="mps">Apple MPS</option>}
        </select></label>
        <label>Gap delivery<select value={gap} disabled={Boolean(state.busy)} onChange={e => setGap(e.currentTarget.value as SessionOpen['gap_policy'])}>
          <option value="preserve">Preserve</option><option value="compress">Compress for playback</option>
        </select></label>
        <button className="primary" disabled={!available?.available || !resolved || Boolean(state.busy) || !pending}
          onClick={() => {
            if (resolved && identity(resolved.id)) void workbench.open({
              dataset, run: resolved.id, detector: resolved.detector as SessionOpen['detector'],
              device, partition, speed, gap_policy: gap,
            });
          }}>{active ? 'Switch replay' : 'Open replay'}</button>
      </div>
      {!available?.available && !state.loadingInventory && <p className="note">This dataset is unavailable. Choose synthetic or prepare MetroPT-3 with the CLI.</p>}
      {available?.available && !models.length && !state.loadingInventory && <p className="note">No compatible saved model is available. Prepare the synthetic demonstration with the CLI.</p>}
      <div className="transport">
        <div className="inline">
          <button disabled={controlsDisabled || !canRun} onClick={() => void control(active?.position ? 'resume' : 'start')}>{active?.position ? 'Resume' : 'Start'}</button>
          <button disabled={controlsDisabled || active?.status !== 'running'} onClick={() => void control('pause')}>Pause</button>
          <button disabled={controlsDisabled || !canRun} onClick={() => void control('step')}>Step</button>
          <button disabled={controlsDisabled || active?.status === 'stopped'} onClick={() => void control('stop')}>Stop</button>
          <button disabled={controlsDisabled} onClick={() => void control('restart')}>Restart</button>
        </div>
        <label>Speed<select aria-label="Playback speed" value={speed} disabled={Boolean(state.busy)} onChange={event => {
          const next = event.currentTarget.value as Session['speed'];
          setSpeed(next);
          if (active?.status === 'running' && !controlsDisabled) void workbench.control({ action: 'resume', speed: next });
        }}>{SPEEDS.map(item => <option key={item}>{item}</option>)}</select></label>
        <form className="seek-form" onSubmit={event => { event.preventDefault();
          const position = Number(seek);
          if (Number.isSafeInteger(position) && position >= 0) void workbench.control({ action: 'seek', position });
        }}>
          <label>Replay position<input aria-label="Replay position" value={seek} onChange={event => setSeek(event.currentTarget.value)}
            type="number" min="0" max="2000000" placeholder="Row position" required disabled={controlsDisabled} /></label>
          <button disabled={controlsDisabled}>Seek</button>
        </form>
        {state.busy && <span className="busy" role="status">{state.busy}</span>}
      </div>
    </Panel>
    <div className="readouts">
      <div><span>Source clock</span><strong className="mono">{frame ? clockLabel(frame.source_timestamp) : 'Awaiting replay'}</strong>
        <small>{active?.dataset === 'metropt3' ? 'Source-local · timezone unresolved' : active ? 'Synthetic UTC' : 'No clock selected'}</small></div>
      <div><span>Observation</span><strong className="mono">{frame ? '#' + number(frame.source_row, 0) : 'Unavailable'}</strong>
        <small>{active ? 'Position ' + number(active.position, 0) + ' · generation ' + active.generation : 'No active session'}</small></div>
      <div><span>Operating regime</span><strong>{frame ? displayName(frame.regime) : 'Unavailable'}</strong>
        <small>{frame?.gap ? 'Telemetry gap' : frame?.measurement_reason ? displayName(frame.measurement_reason) : frame ? 'Recorded observation' : 'Awaiting observation'}</small></div>
      <div><span>Anomaly score</span><strong className={'mono ' + (frame?.score != null && frame.threshold != null && frame.score > frame.threshold ? 'alert' : '')}>{number(frame?.score, 4)}</strong>
        <small>{frame?.score_unavailable_reason ? displayName(frame.score_unavailable_reason) : 'Frozen threshold ' + number(frame?.threshold, 4)}</small></div>
    </div>
    {state.historyBreak && <p className="notice">{state.historyBreak}</p>}
    <div className="operations-grid">
      <Charts key={active ? active.id + active.generation : 'none'} rows={rows} channels={channels} incidents={state.incidents} scoring
        inspect={row => active && choose({ generation: active.generation, position: row.position })} />
      <aside className="stack" aria-label="Replay diagnostics and attribution">
        <Panel title="Incident state" extra={frame && <span className={'tag ' + (frame.incident_state === 'confirmed' ? 'fault' : '')}>{displayName(frame.incident_state)}</span>}>
          <Values data={{ detector: active ? detectorName(active.detector) : null, model: active?.run ? short(active.run) : null,
            artifact: frame ? short(frame.model_artifact_sha256) : null, retained_incidents: state.incidents.length }} />
        </Panel>
        <Attribution frame={frame} />
        <ReplayQuality report={liveQuality} />
        <Drift data={state.drift ?? diagnostics.drift} />
        <Panel title="Replay diagnostics"><Values data={{
          delivery: active?.status, stream_events: state.streamEvents, reconnects: state.reconnects,
          journal_high_water: diagnostics.journal_peak, inference_failures: diagnostics.inference_failures,
          processing_rows_per_second: diagnostics.processing_rows_per_second,
          last_seek_seconds: diagnostics.last_seek_seconds,
        }} /></Panel>
      </aside>
    </div>
  </main>;
}

export function measurementMap(data: unknown): Record<string, number | null> {
  if (!object(data)) return {};
  return Object.fromEntries(Object.entries(data).filter((entry): entry is [string, number | null] =>
    entry[1] === null || typeof entry[1] === 'number'));
}
