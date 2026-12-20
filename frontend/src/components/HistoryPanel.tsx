import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import Icon from './Icon';
import Modal from './Modal';
import type { SavedRun } from '../lib/history';
import { historyStatus } from '../lib/history';
const dateFormat = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short' });

type Props = { onClose: () => void; refreshKey: string; pendingId: string; busy: boolean; lastDeleted: SavedRun | null; onDelete: (run: SavedRun) => Promise<void>; onRestore: (run: SavedRun) => Promise<void>; onPurge: (run: SavedRun) => Promise<void>; };
export default function HistoryPanel({ onClose, refreshKey, pendingId, busy, lastDeleted, onDelete, onRestore, onPurge }: Props) {
  const [runs, setRuns] = useState<SavedRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [trashed, setTrashed] = useState(false);
  const [actionError, setActionError] = useState('');
  const [confirming, setConfirming] = useState('');
  async function permanentlyDelete(run: SavedRun) {
    setActionError('');
    try { await onPurge(run); setConfirming(''); }
    catch (reason) { setActionError(reason instanceof Error ? reason.message : 'Could not permanently delete this analysis.'); }
  }
  async function change(run: SavedRun, restore: boolean) {
    setActionError('');
    try { await (restore ? onRestore(run) : onDelete(run)); }
    catch (reason) { setActionError(reason instanceof Error ? reason.message : 'Could not update this analysis.'); }
  }
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    let timer: ReturnType<typeof setTimeout>;
    const load = () => api<{ runs: SavedRun[] }>(trashed ? '/trash' : '/runs', { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) {
        setRuns(data.runs); setError('');
        if (data.runs.some(run => run.status === 'running')) timer = setTimeout(load, 3000);
      } })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load history.'); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh, refreshKey, trashed]);
  const query = search.trim().toLowerCase();
  const filtered = runs.filter(run => `${run.question} ${run.answer}`.toLowerCase().includes(query));
  return <Modal title="History" onClose={onClose} className="history-modal">
    <p className="modal-intro">Conversations are saved as soon as an analysis starts.</p>
    <div className="history-view-toggle" role="group" aria-label="History View"><button aria-pressed={!trashed} onClick={() => { setTrashed(false); setActionError(''); setConfirming(''); }}>Saved</button><button aria-pressed={trashed} onClick={() => { setTrashed(true); setActionError(''); setConfirming(''); }}>Trash</button></div>
    <div className="history-toolbar">
      <label className="history-search"><span className="sr-only">Search History</span><input type="search" placeholder="Search questions or answers" value={search} onChange={event => setSearch(event.target.value)}/></label>
      <button className="button" onClick={() => setRefresh(value => value + 1)} disabled={loading} aria-label="Refresh History"><Icon name="reset" size={15}/>Refresh</button>
    </div>
    {actionError && <p className="history-action-error" role="alert">{actionError}</p>}
    {lastDeleted && !trashed && <div className="history-deleted-notice" role="status"><span>Analysis moved to Trash</span><button className="text-button" disabled={busy || !!pendingId} onClick={() => { void change(lastDeleted, true); }}>Undo</button></div>}
    <div className="history-scroll" aria-busy={loading}>
      {loading ? <div className="history-state" role="status"><i className="spinner"/>Loading {trashed ? 'trash' : 'history'}…</div> : error ? <div className="history-state history-error" role="alert"><Icon name="info"/><p>{error}</p><button className="button" onClick={() => setRefresh(value => value + 1)}>Try Again</button></div> : runs.length === 0 ? <div className="history-state"><Icon name={trashed ? 'trash' : 'history'} size={28}/><h3>{trashed ? 'Trash Is Empty' : 'No Saved Analyses Yet'}</h3><p>{trashed ? 'Deleted analyses can be restored here.' : 'Start an analysis to see it here immediately.'}</p></div> : <>
        <p className="history-count" role="status">{query ? `${filtered.length} of ${runs.length}` : runs.length} {trashed ? 'deleted' : 'saved'} {runs.length === 1 ? 'analysis' : 'analyses'}<span>Newest First</span></p>
        {filtered.length === 0 ? <div className="history-state"><h3>No Matching Analyses</h3><p>Try another question or keyword.</p><button className="button" onClick={() => setSearch('')}>Clear Search</button></div> : <ol className="history-list">{filtered.map(run => <li key={run.id}>
          <article className="history-record" aria-labelledby={`history-${run.id}`}>
            <div className="history-record-meta"><time dateTime={new Date(run.updated_at * 1000).toISOString()}>{dateFormat.format(run.updated_at * 1000)}</time>{(run.turn_count || 1) > 1 && <span>{run.turn_count} Questions</span>}<span className="history-saved">{trashed ? 'Deleted' : <>{run.status === 'running' ? <i className="spinner"/> : run.status === 'completed' ? <Icon name="check" size={12}/> : <Icon name="info" size={12}/>} {historyStatus[run.status]}</>}</span></div>
            <h3 id={`history-${run.id}`}>{run.question}</h3>
            {run.answer && <p className="history-answer">{run.answer}</p>}
            <div className="history-usage">{run.tokens != null && <span>{run.tokens.toLocaleString()} tokens</span>}{run.calls != null && <span>{run.calls} API calls</span>}</div>
            <div className="history-actions">{trashed ? confirming === run.id ? <div className="history-purge-confirm" role="group" aria-label="Confirm Permanent Deletion"><p>Permanently delete this analysis and its local files? This cannot be undone.</p><div><button className="button" autoFocus disabled={!!pendingId} onClick={() => setConfirming('')}>Cancel</button><button className="button danger-button" disabled={busy || !!pendingId} onClick={() => { void permanentlyDelete(run); }}>{pendingId === run.id && <i className="spinner"/>}Delete Permanently</button></div></div> : <><button className="button" disabled={busy || !!pendingId} onClick={() => { void change(run, true); }}>{pendingId === run.id ? <i className="spinner"/> : <Icon name="reset" size={15}/>}Restore</button><button className="text-button history-delete" disabled={busy || !!pendingId} onClick={() => setConfirming(run.id)} aria-label={`Permanently Delete: ${run.question}`}><Icon name="trash" size={14}/>Delete Permanently</button></> : <><a className="text-button" href={run.run_url} target="_blank" rel="noopener noreferrer">View Run<Icon name="arrow" size={14}/></a>{run.canvas_url && <a className="button" href={run.canvas_url} target="_blank" rel="noopener noreferrer">Open Trajectory Canvas<Icon name="arrow" size={15}/></a>}<button className="text-button history-delete" disabled={busy || !!pendingId || run.status === 'running'} onClick={() => { void change(run, false); }} aria-label={`Delete Analysis: ${run.question}`}>{pendingId === run.id ? <i className="spinner"/> : <Icon name="trash" size={14}/>}Delete</button></>}</div>
          </article>
        </li>)}</ol>}
      </>}
    </div>
    <footer className="history-footer">{trashed ? 'Trash and its local files are permanently cleared when the server stops.' : 'Deleted analyses can be restored from Trash until the server stops.'}</footer>
  </Modal>;
}
