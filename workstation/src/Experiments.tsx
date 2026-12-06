import { useState } from 'react';
import type { Run, RunMetadata } from './api';
import { clockText, detectorName, dict, number, short } from './format';
import { Details, Empty, PageTitle, Panel, Table, Values, useReport } from './ui';

const LIMIT = 16;

export default function Experiments() {
  const [offset, setOffset] = useState(0);
  const [selected, select] = useState<string | null>(null);
  const inventory = useReport<{ items: Run[]; total: number }>('/api/v1/runs', { limit: LIMIT, offset });
  const items = inventory.value?.items ?? [];
  const active = items.find(item => item.id === selected) ?? items[0];
  const details = useReport<RunMetadata>(active ? '/api/v1/runs/' + active.id : null);
  const data = details.value;
  const synthetic = data?.dataset === 'synthetic';
  const period = (field: Record<string, unknown>, key: string) =>
    clockText(typeof field[key] === 'number' ? field[key] : null, synthetic);

  return <main id="main">
    <PageTitle title="Experiments" detail="Inspect immutable saved runs and their model provenance" />
    <Panel title="Saved run registry" extra={<span className="count mono">{inventory.value?.total ?? 0} runs</span>}>
      {items.length ? <Table label="Saved run inventory" headers={['Run', 'Dataset', 'Detector', 'Seed', 'Event labels']}>
        {items.map(item => <tr key={item.id} className={item.id === active?.id ? 'selected' : undefined}>
          <td><button className="table-link mono" title={item.id} aria-pressed={item.id === active?.id} onClick={() => select(item.id)}>{short(item.id)}</button></td>
          <td>{item.dataset === 'synthetic' ? 'Synthetic' : 'MetroPT-3'}</td>
          <td>{item.detectors.map(detectorName).join(', ')}</td>
          <td className="mono">{item.seed ?? 'See run'}</td>
          <td>{item.authoritative_event_metrics ? 'Synthetic truth' : 'Conditional only'}</td>
        </tr>)}
      </Table> : <Empty>{inventory.loading ? 'Loading saved runs.' : inventory.error ?? 'No saved runs were found in the local registry.'}</Empty>}
      <div className="pager"><button disabled={!offset || inventory.loading} onClick={() => setOffset(offset - LIMIT)}>Previous</button>
        <button disabled={offset + LIMIT >= (inventory.value?.total ?? 0) || inventory.loading} onClick={() => setOffset(offset + LIMIT)}>Next page</button>
      </div>
    </Panel>
    {active && <Panel title="Run details" extra={<span className="mono count">{short(active.id)}</span>}>
      {!data ? <Empty>{details.loading ? 'Checking saved run metadata.' : 'Verified details are unavailable for this run.'}</Empty> : <>
        <div className="metadata-grid">
          <Values data={{
            run: data.id, dataset_identity: data.dataset_sha256, frozen_protocol: data.protocol_sha256,
            feature_schema: data.feature_schema_sha256, commit: data.commit_sha, training_seed: data.training_seed,
          }} />
          <Values data={{
            training_start: period(dict(data.training), 'start_clock_s'), training_end: period(dict(data.training), 'end_clock_s'),
            validation_start: period(dict(data.validation), 'start_clock_s'), validation_end: period(dict(data.validation), 'end_clock_s'),
            original_evidence: data.evidence.original, fresh_evidence: data.evidence.fresh,
          }} />
        </div>
        <Table label="Saved numeric model artifacts" headers={['Detector', 'Artifact SHA-256', 'Bytes', 'Frozen threshold']}>
          {Object.entries(data.models).map(([name, model]) =>
            <tr key={name}><td>{detectorName(name)}</td><td className="mono" title={String(dict(model).artifact_sha256)}>{short(String(dict(model).artifact_sha256))}</td>
              <td className="mono">{number(dict(model).bytes, 0)}</td><td className="mono">{number(dict(model).threshold, 5)}</td></tr>)}
        </Table>
        <div className="detail-grid">
          <details><summary>Architecture and artifact metadata</summary><Details data={data.models} /></details>
          <details><summary>Feature ordering</summary><ol className="features">{data.feature_names.map(name => <li key={name}>{name}</li>)}</ol></details>
          <details><summary>Recorded environment</summary><Details data={data.environment} /></details>
          <details><summary>Training measurements</summary><Details data={data.training} /></details>
        </div>
      </>}
    </Panel>}
  </main>;
}
