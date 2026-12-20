import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import type { SavedRun } from '../lib/history';
import { historyStatus } from '../lib/history';
import Icon from './Icon';

export type PendingTask = { id: string; question: string; stage: 'uploading' | 'starting' | 'failed' | 'cancelled'; upload: number };
const pendingStatus = { uploading: 'Uploading video', starting: 'Starting analysis', failed: 'Could not start', cancelled: 'Stopped' };
type Props = {
  open: boolean; mobile: boolean; busy: boolean; selectedId: string; refreshKey: string;
  onClose: () => void; onNew: () => void; onHistory: () => void;
  onSettings: () => void; onSelect: (run: SavedRun) => void;
  pendingId: string; onDelete: (run: SavedRun) => void;
  pendingTasks: PendingTask[]; onSelectPending: (id: string) => void; onDismissPending: (id: string) => void;
};

export default function Sidebar({ open, mobile, busy, selectedId, refreshKey, onClose, onNew, onHistory, onSettings, onSelect, pendingId, onDelete, pendingTasks, onSelectPending, onDismissPending }: Props) {
  const [runs, setRuns] = useState<SavedRun[]>([]);
  const [failed, setFailed] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const refresh = () => api<{ runs: SavedRun[] }>('/runs', { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) {
        setRuns(data.runs); setFailed(false);
        if (data.runs.some(run => run.status === 'running')) timer = setTimeout(refresh, 3000);
      } })
      .catch(() => { if (!controller.signal.aborted) { setFailed(true); timer = setTimeout(refresh, 3000); } });
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refreshKey]);
  useEffect(() => {
    if (!mobile || !dialog.current) return;
    const element = dialog.current;
    if (open) element.showModal();
    else element.close();
    return () => element.close();
  }, [open, mobile]);
  const navigation = <aside id="sidebar" className={`chat-sidebar ${open ? 'is-open' : ''}`} inert={!open} aria-label="Navigation">
      <div className="sidebar-brand"><span className="logo-lockup"><img src="/videopus-lockup.png" alt="Videopus"/></span><button className="chat-icon" onClick={onClose} aria-label="Close Sidebar" title="Close Sidebar"><Icon name="sidebar" size={20}/></button></div>
      <button className="sidebar-action new-chat" onClick={onNew}><Icon name="edit" size={20}/><span>New Task</span></button>
      <div className="sidebar-history">
        <button className="sidebar-history-title" onClick={onHistory} aria-haspopup="dialog">History</button>
        {failed && <button className="sidebar-history-retry" onClick={onHistory}>Could not load history. Retry</button>}
        <ol className="sidebar-runs">{pendingTasks.map(task => <li key={task.id} className={selectedId === task.id ? 'selected' : ''}>
          <button className="sidebar-run" onClick={() => onSelectPending(task.id)} title={`${task.question} · ${pendingStatus[task.stage]}${task.stage === 'uploading' ? ` ${task.upload}%` : ''}`} aria-current={selectedId === task.id ? 'page' : undefined}>{task.stage === 'uploading' || task.stage === 'starting' ? <i className="spinner" aria-label={pendingStatus[task.stage]}/> : <Icon name="info" size={12}/>} {task.question}</button>
          {(task.stage === 'failed' || task.stage === 'cancelled') && <div className="sidebar-run-actions"><button className="sidebar-delete chat-icon" onClick={() => onDismissPending(task.id)} aria-label={`Dismiss Task: ${task.question}`} title="Dismiss"><Icon name="close" size={14}/></button></div>}
        </li>)}{runs.map(run => <li key={run.id} className={selectedId === run.id ? 'selected' : ''}>
          <button className="sidebar-run" onClick={() => onSelect(run)} title={`${run.question} · ${historyStatus[run.status]}`} aria-current={selectedId === run.id ? 'page' : undefined}>{run.status === 'running' && <i className="spinner" aria-label="Running"/>}{run.question}</button>
          <div className="sidebar-run-actions">{run.canvas_url && <a className="sidebar-canvas chat-icon" href={run.canvas_url} target="_blank" rel="noopener noreferrer" aria-label={`Open Canvas: ${run.question}`} title="Open Trajectory Canvas"><Icon name="external" size={15}/></a>}<button className="sidebar-delete chat-icon" onClick={() => onDelete(run)} disabled={busy || !!pendingId || run.status === 'running'} aria-label={`Delete Analysis: ${run.question}`} title="Delete Analysis">{pendingId === run.id ? <i className="spinner"/> : <Icon name="trash" size={16}/>}</button></div>
        </li>)}</ol>
      </div>
      <button className="sidebar-action sidebar-settings" onClick={onSettings} disabled={busy}><Icon name="settings" size={20}/><span>API Settings</span></button>
    </aside>;
  return mobile ? <dialog ref={dialog} className="mobile-sidebar-modal" aria-label="Navigation" onCancel={event => { event.preventDefault(); onClose(); }} onClick={event => {
    if (event.target === dialog.current && event.clientX > dialog.current.getBoundingClientRect().right) onClose();
  }}>{navigation}</dialog> : navigation;
}
