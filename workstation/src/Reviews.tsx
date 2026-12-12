import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ApiError } from './api';
import type { ReviewPage, SavedReview } from './api';
import { clockText, displayName, short } from './format';
import { workbench } from './store';
import { Empty, Panel, Table, useReport, Values } from './ui';

const path = '/api/v1/incident-reviews';

function ReviewEditor({ item, onSave, reload }: { item: SavedReview; onSave(): void; reload(): void }) {
  const [state, setState] = useState(item.state);
  const [note, setNote] = useState(item.note);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const [conflict, setConflict] = useState(false);
  const cancel = useRef<AbortController | null>(null);
  useEffect(() => () => cancel.current?.abort(), []);
  async function save(event: FormEvent) {
    event.preventDefault();
    if (pending || conflict) return;
    const controller = new AbortController();
    cancel.current = controller;
    setPending(true);
    setMessage('');
    try {
      await workbench.api.mutate<SavedReview>(path + '/' + item.bundle, 'POST', {
        expected_revision: item.revision, manifest_sha256: item.manifest_sha256, state, note,
      }, 15_000, controller.signal);
      if (!controller.signal.aborted) onSave();
    } catch (error) {
      if (controller.signal.aborted) return;
      setConflict(error instanceof ApiError && ['review_revision_conflict', 'review_evidence_changed'].includes(error.code));
      setMessage(error instanceof Error ? error.message : 'The review could not be saved.');
      workbench.report(error);
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }
  return <form onSubmit={event => void save(event)} className="review-form">
    <label>Review state<select value={state} disabled={pending || conflict} onChange={event => setState(event.target.value as SavedReview['state'])}>
      <option value="unreviewed">Unreviewed</option><option value="investigating">Investigating</option><option value="reviewed">Reviewed</option>
    </select></label>
    <label>Operator note<textarea maxLength={500} rows={3} value={note} disabled={pending || conflict}
      onChange={event => setNote(event.target.value)} /></label>
    <div className="panel-actions">
      <button className="primary" disabled={pending || conflict || (state === item.state && note === item.note)}>Save review</button>
      <span className="count">Revision {item.revision} · {note.length} / 500</span>
    </div>
    {message && <p role="alert">{message}</p>}
    {conflict && <button type="button" onClick={reload}>Discard draft and load latest review</button>}
  </form>;
}

function ReviewDetail({ bundle, onSave, reload }: { bundle: string; onSave(): void; reload(): void }) {
  const detail = useReport<SavedReview>(path + '/' + bundle);
  if (detail.loading) return <p role="status">Verifying saved evidence…</p>;
  if (!detail.value || detail.error) return <p role="alert">The saved bundle or its review could not be verified.</p>;
  const item = detail.value;
  const synthetic = item.source_clock === 'synthetic_utc';
  return <>
    <div className="review-summary">
      <strong>Incident #{item.incident.id}</strong>
      <span className="tag">{displayName(item.incident.state)}</span>
      <span className="count">{item.rows} verified source rows</span>
    </div>
    <Values data={{ confirmed: clockText(item.incident.start, synthetic),
      observed_end: clockText(item.incident.end, synthetic),
      clock_basis: synthetic ? 'Synthetic UTC' : 'Dataset local time',
      source_rows: item.incident.first_row + ' to ' + item.incident.last_row }} />
    <ReviewEditor item={item} onSave={onSave} reload={reload} />
    <details className="review-identity"><summary>Evidence identity</summary>
      <Values data={{ bundle: item.bundle, 'Manifest SHA-256': item.manifest_sha256, bundle_format: item.version,
        session: item.session, generation: item.generation }} />
    </details>
  </>;
}

function ReviewList({ offset, page, bundle, select }: { offset: number; page(next: number): void; bundle: string | null; select(id: string): void }) {
  const limit = 4;
  const result = useReport<ReviewPage>(path, { offset, limit });
  if (result.loading) return <p role="status">Checking exported evidence…</p>;
  if (result.error || !result.value) return <p role="alert">The local evidence inventory could not be loaded.</p>;
  const { items, unavailable, total } = result.value;
  return <>
    {items.length > 0 && <Table label="Verified saved bundles" headers={['Bundle', 'Incident', 'Review']}>
      {items.map(item => <tr key={item.bundle} className={bundle === item.bundle ? 'selected' : undefined}>
        <td><button className="table-link mono" aria-pressed={bundle === item.bundle} onClick={() => select(item.bundle)}>{short(item.bundle)}</button></td>
        <td>#{item.incident.id} · G{item.generation}</td><td>{displayName(item.state)}</td>
      </tr>)}
    </Table>}
    {total === 0 && <Empty>Export an incident to start a saved review.</Empty>}
    {unavailable.length > 0 && <p role="alert">Could not verify {unavailable.length} saved {unavailable.length === 1 ? 'bundle' : 'bundles'} on this page.</p>}
    {total > limit && <div className="panel-actions">
      <span className="count">{offset + 1}–{Math.min(total, offset + limit)} of {total}</span>
      <button disabled={offset === 0} onClick={() => page(offset - limit)}>Previous bundles</button>
      <button disabled={offset + limit >= total} onClick={() => page(offset + limit)}>Next bundles</button>
    </div>}
  </>;
}

export function Reviews({ initialBundle }: { initialBundle: string | null }) {
  const [bundle, select] = useState(initialBundle);
  const [offset, page] = useState(0);
  const [listRevision, refreshList] = useState(0);
  const [revision, refresh] = useState(0);
  const [notice, setNotice] = useState('');
  return <section id="saved-reviews" aria-label="Saved incident reviews" className="incident-grid">
    <Panel title="Saved incident reviews" extra={<button onClick={() => refreshList(value => value + 1)}>Refresh bundles</button>}>
      <ReviewList key={listRevision} offset={offset} page={page} bundle={bundle} select={id => { setNotice(''); select(id); }} />
    </Panel>
    <Panel title="Saved review" extra={bundle && <span className="tag">Local evidence</span>}>
      {notice && <p role="status">{notice}</p>}
      {bundle ? <ReviewDetail key={bundle + ':' + revision} bundle={bundle}
        onSave={() => { setNotice('Review saved.'); refreshList(value => value + 1); refresh(value => value + 1); }} reload={() => refresh(value => value + 1)} />
        : <Empty>Select a verified bundle to review its recorded incident.</Empty>}
    </Panel>
  </section>;
}
