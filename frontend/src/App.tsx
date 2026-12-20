import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import TaskInput from './components/TaskInput';
import type { TaskState } from './components/TaskInput';
import type { StopMode } from './components/StopMenu';
import Results from './components/Results';
import Icon from './components/Icon';
import Sidebar from './components/Sidebar';
import type { PendingTask } from './components/Sidebar';
import type { SavedRun } from './lib/history';
import { api, uploadVideo } from './lib/api';
import { configured } from './lib/settings';
import { loadProfiles, saveProfiles, selectProfile } from './lib/profiles';
import type { ProfileStore } from './lib/profiles';
import { persistProfileCredentials } from './lib/credentials';
import { applyRunEvent, emptyResult, normalizeTrajectory } from './lib/trajectory';
import type { ResultView } from './lib/trajectory';
import { DEFAULT_CONTEXT_MODE, questionSource } from './lib/conversation';
import type { ContextMode, TaskVideo } from './lib/conversation';
import { restoreToolMode } from './lib/toolMode';
import type { ToolMode } from './lib/toolMode';
import { captureConfiguration, configurationRequest, restoreConfiguration } from './lib/runConfiguration';
import type { RunConfiguration } from './lib/runConfiguration';

const SettingsPanel = lazy(() => import('./components/SettingsPanel'));
const HistoryPanel = lazy(() => import('./components/HistoryPanel'));
type CompletedTurn = { id: string; view: ResultView; canvasUrl: string };
type RunAttempt = { question: string; toolMode: ToolMode; file: File | null; video: TaskVideo | null; mode: ContextMode; uploadId: string | null; previous: CompletedTurn[]; configuration: RunConfiguration };
type RunLaunch = PendingTask & { original: RunAttempt; retryId?: string; controller: AbortController; stopped: boolean; pending: boolean; error: string };
export default function App() {
  const [profiles, setProfiles] = useState(loadProfiles);
  const activeProfile = profiles.profiles.find(profile => profile.id === profiles.activeId);
  const [configuration, setConfiguration] = useState<RunConfiguration | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [historyPending, setHistoryPending] = useState('');
  const [lastDeleted, setLastDeleted] = useState<SavedRun | null>(null);
  const historyMutation = useRef(false);
  const [question, setQuestion] = useState('');
  const [toolMode, setToolMode] = useState<ToolMode>('auto');
  const [file, setFile] = useState<File | null>(null);
  const [savedVideo, setSavedVideo] = useState<TaskVideo | null>(null);
  const [contextMode, setContextMode] = useState<ContextMode>(DEFAULT_CONTEXT_MODE);
  const [view, setView] = useState<ResultView>(() => emptyResult());
  const [earlierTurns, setEarlierTurns] = useState<CompletedTurn[]>([]);
  const completedThread = useRef<CompletedTurn[]>([]);
  const [status, setStatus] = useState<TaskState>('idle');
  const [error, setError] = useState('');
  const workspaceVersion = useRef(0);
  const [notice, setNotice] = useState('');
  const [upload, setUpload] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const [phase, setPhase] = useState('');
  const [canvasUrl, setCanvasUrl] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [finishingRunId, setFinishingRunId] = useState('');
  const [stopPendingId, setStopPendingId] = useState('');
  const stopRequests = useRef(new Set<string>());
  const finishRequested = status === 'running' && !!selectedId && finishingRunId === selectedId;
  const [openingRun, setOpeningRun] = useState(false);
  const [canRetry, setCanRetry] = useState(false);
  const attempt = useRef<RunAttempt | null>(null);
  const retryRunId = useRef('');
  const retryMode = useRef<ContextMode>('fresh');
  const retryToolMode = useRef<ToolMode>('auto');
  const launching = useRef<RunLaunch | null>(null);
  const launches = useRef(new Map<string, RunLaunch>());
  const [pendingTasks, setPendingTasks] = useState<PendingTask[]>([]);
  const [mobile, setMobile] = useState(() => window.matchMedia('(max-width: 760px)').matches);
  const [sidebarOpen, setSidebarOpen] = useState(() => !window.matchMedia('(max-width: 760px)').matches);
  const thread = useRef<HTMLDivElement>(null);
  const followOutput = useRef(true);
  const source = useRef<EventSource | null>(null);
  const runId = useRef('');
  const active = useRef(false);
  const watchdog = useRef<ReturnType<typeof setTimeout> | null>(null);
  const busy = openingRun || status === 'running' || status === 'uploading';
  const hasThread = !!view.question;
  function commitProfiles(next: ProfileStore) {
    try { saveProfiles(next); }
    catch { throw new Error('Could not save configurations in this browser. Free some local storage and retry.'); }
    setProfiles(next);
  }
  function chooseConfiguration(profileId: string) {
    if (busy || configuration || hasThread) return;
    try { commitProfiles(selectProfile(profiles, profileId)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not switch configurations.'); }
  }
  function restoreVideo(id: string, response: { video?: Omit<TaskVideo, 'runId'> }) {
    setFile(null);
    setSavedVideo(response.video ? { ...response.video, name: response.video.name === 'Current video' ? 'Current Video' : response.video.name, runId: id } : null);
  }
  function restoreConversation(response: any, fallbackId: string) {
    const id = response.id || fallbackId;
    setConfiguration(current => restoreConfiguration(response.configuration, current || captureConfiguration(activeProfile)));
    const previous = (response.previous_runs || []).map((turn: any) => ({ id: turn.id, view: normalizeTrajectory(turn.result), canvasUrl: turn.canvas_url || '' }));
    const current = { id, view: normalizeTrajectory(response.result), canvasUrl: response.canvas_url || '' };
    completedThread.current = [...previous, current];
    setEarlierTurns(previous); setView(current.view); setCanvasUrl(current.canvasUrl);
    runId.current = id; setSelectedId(id); restoreVideo(id, response);
    setContextMode(DEFAULT_CONTEXT_MODE);
    // The composer starts the next question; Retry belongs to the completed turn.
    setToolMode('auto'); retryToolMode.current = restoreToolMode(response.tool_mode ?? response.result?.trajectory?.tool_mode);
    retryRunId.current = id; retryMode.current = response.result?.trajectory?.conversation?.mode === 'continue' ? 'continue' : 'fresh'; setCanRetry(!!response.can_retry);
    window.history.replaceState(null, '', `?run=${id}`);
  }

  useEffect(() => {
    const media = window.matchMedia('(max-width: 760px)');
    const change = () => { setMobile(media.matches); setSidebarOpen(!media.matches); };
    media.addEventListener('change', change);
    return () => media.removeEventListener('change', change);
  }, []);
  useEffect(() => {
    if (busy && followOutput.current && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [view, busy]);

  useEffect(() => {
    active.current = true;
    let saved = '';
    const linkedRun = new URLSearchParams(window.location.search).get('run') || '';
    if (/^[a-f0-9]{32}$/.test(linkedRun)) saved = linkedRun;
    else try { saved = sessionStorage.getItem('videopus:active-run') || ''; } catch { /* private browsing */ }
    if (saved) {
      setStatus('running'); watchRun(saved, true);
    }
    return () => { active.current = false; source.current?.close(); for (const launch of launches.current.values()) launch.controller.abort(); if (watchdog.current) clearTimeout(watchdog.current); };
  }, []);
  useEffect(() => {
    if (status !== 'running') return;
    const timer = setInterval(() => setElapsed(value => value + 1), 1000);
    return () => clearInterval(timer);
  }, [status]);
  useEffect(() => { if (!notice) return; const timeout = setTimeout(() => setNotice(''), 4000); return () => clearTimeout(timeout); }, [notice]);

  function endWatch() {
    source.current?.close(); source.current = null;
    if (watchdog.current) clearTimeout(watchdog.current);
    try { sessionStorage.removeItem('videopus:active-run'); } catch { /* optional resume */ }
  }
  function watchRun(id: string, resuming = false) {
    source.current?.close();
    if (watchdog.current) clearTimeout(watchdog.current);
    runId.current = id;
    retryRunId.current = id;
    setSelectedId(id);
    try { sessionStorage.setItem('videopus:active-run', id); } catch { /* optional resume */ }
    let lastEvent = 0;
    let finishing = false;
    let restoredInput = false;
    let reportFailure = !resuming;
    let lastStatusError = '';
    const eventSource = new EventSource(`/api/runs/${id}/events`);
    source.current = eventSource;
    const isCurrent = () => active.current && runId.current === id && source.current === eventSource;
    eventSource.addEventListener('update', event => {
      if (!isCurrent()) return;
      const data = JSON.parse((event as MessageEvent).data);
      if (data.sequence <= lastEvent) return;
      lastEvent = data.sequence;
      if (data.type === 'run_started') setView(v => ({ ...v, question: data.question, overviewStatus: data.global_sampling_reused ? 'reused' : v.overviewStatus }));
      else setView(prev => applyRunEvent(prev, data));
    });
    async function reconcile() {
      if (finishing || !isCurrent()) return;
      try {
        const response = await api(`/runs/${id}`);
        if (finishing || !isCurrent()) return;
        lastStatusError = '';
        setElapsed(response.elapsed ?? 0); setPhase(response.phase || '');
        if (response.finish_requested) setFinishingRunId(id);
        if (response.status === 'running') setView(current => ({ ...current,
          answerNowReady: !!response.can_answer_now, answerNowRequested: !!response.answer_now_requested }));
        if (response.request && !restoredInput) {
          restoredInput = true;
          setConfiguration(current => restoreConfiguration(response.configuration, current || captureConfiguration(activeProfile)));
          retryMode.current = response.request.context_mode;
          retryToolMode.current = restoreToolMode(response.request.tool_mode);
          setToolMode(retryToolMode.current);
          const previous = (response.previous_runs || []).map((turn: any) => ({ id: turn.id, view: normalizeTrajectory(turn.result), canvasUrl: '' }));
          completedThread.current = previous; setEarlierTurns(previous);
          setView(current => ({ ...current, question: response.request.question, overviewStatus: response.request.context_mode === 'continue' ? 'reused' : current.overviewStatus }));
          if (!attempt.current) {
            restoreVideo(response.request.source_run_id || id, response);
            setContextMode(response.request.context_mode);
          }
        }
        // Reloading a finished run restores its state, not its old alert.
        if (response.status === 'running') { reportFailure = true; return; }
        finishing = true;
        setStatus(response.status);
        if (response.status === 'completed') {
          restoreConversation(response, id);
        } else {
          setCanRetry(!!response.can_retry);
          if (reportFailure && (response.error || response.status === 'failed')) setError(response.error || 'Run failed. Check your model configuration and video format.');
        }
        endWatch();
      } catch (e) {
        if (!isCurrent()) return;
        const message = e instanceof Error ? e.message : 'Could not read the run status.';
        // Repeated background failures must not reopen a manually dismissed alert.
        if (message !== lastStatusError) { lastStatusError = message; setError(message); }
        if (finishing || message.includes('not found')) { finishing = true; endWatch(); setStatus('failed'); }
      }
    }
    eventSource.addEventListener('done', () => { eventSource.close(); void reconcile(); });
    eventSource.onerror = () => { void reconcile(); };
    const check = async () => { await reconcile(); if (!finishing && isCurrent()) watchdog.current = setTimeout(check, 3000); };
    void check();
  }
  async function submit() {
    if (busy || launching.current?.pending) return;
    setError('');
    const prompt = question.trim();
    if (!file && !savedVideo) { setError('Please select a video first.'); return; }
    if (!prompt) { setError('Please enter a question.'); return; }
    const bound = configuration || captureConfiguration(activeProfile);
    if (bound.profile && !configured(bound.profile.settings)) { setError('Enter a Base URL and model name in API Settings before starting a new task.'); if (!configuration) setSettingsOpen(true); return; }
    attempt.current = { question: prompt, toolMode, file, video: savedVideo, mode: file ? 'fresh' : contextMode,
      uploadId: null, previous: !file && contextMode === 'continue' ? [...completedThread.current] : [], configuration: bound };
    retryRunId.current = '';
    retryMode.current = attempt.current.mode;
    retryToolMode.current = toolMode;
    await startAttempt(attempt.current);
  }
  async function retry() {
    if (busy || launching.current?.pending || !canRetry) return;
    const id = retryRunId.current;
    const original = id ? { question: view.question, toolMode: retryToolMode.current, file: null, video: savedVideo,
      mode: retryMode.current, uploadId: null, previous: earlierTurns, configuration: configuration || captureConfiguration(activeProfile) } : attempt.current;
    if (original?.configuration.profile && !configured(original.configuration.profile.settings)) { setError('This conversation has no usable configuration. Start a new task after configuring API Settings.'); return; }
    if (original) await startAttempt(original, id || undefined, true);
  }
  async function startAttempt(original: RunAttempt, retryId?: string, isRetry = false) {
    workspaceVersion.current++;
    if (launching.current) launches.current.delete(launching.current.id);
    const needsUpload = !retryId && original.file && !original.uploadId;
    const launch: RunLaunch = { id: `pending-${crypto.randomUUID()}`, question: original.question, original, retryId,
      stage: needsUpload ? 'uploading' : 'starting', upload: 0, controller: new AbortController(), stopped: false,
      pending: true, error: '' };
    launches.current.set(launch.id, launch); launching.current = launch; refreshPendingTasks();
    const isCurrent = () => active.current && launching.current === launch;
    setCanRetry(true); setError('');
    setConfiguration(original.configuration);
    endWatch(); runId.current = '';
    setSelectedId(launch.id); followOutput.current = true;
    setEarlierTurns(original.previous);
    setView({ ...emptyResult(original.question), overviewStatus: original.mode === 'continue' ? 'reused' : 'waiting' });
    setToolMode(restoreToolMode(original.toolMode));
    setCanvasUrl(''); setElapsed(0); setPhase(''); setUpload(0); setStatus(needsUpload ? 'uploading' : 'running');
    try {
      if (needsUpload) original.uploadId = (await uploadVideo(original.file!, launch.controller.signal, value => {
        launch.upload = value; refreshPendingTasks();
        if (isCurrent()) setUpload(value);
      })).upload_id;
      if (launch.stopped) throw new DOMException('Upload cancelled', 'AbortError');
      launch.stage = 'starting'; refreshPendingTasks();
      if (isCurrent()) setStatus('running');
      // Do not abort this small request: if Stop is pressed while the server
      // starts a process, wait for its ID and explicitly cancel that process.
      const started = await api(retryId ? `/runs/${retryId}/retry` : '/runs', { method: 'POST', body: JSON.stringify(retryId ? configurationRequest(original.configuration) : {
        ...questionSource(original.uploadId, original.video, original.mode, original.file?.name),
        question: original.question, tool_mode: original.toolMode, ...configurationRequest(original.configuration),
      }) });
      let cancelled = false;
      if (launch.stopped) {
        try { await api(`/runs/${started.id}/cancel`, { method: 'POST' }); cancelled = true; }
        catch (reason) { launch.error = reason instanceof Error ? reason.message : 'Could not stop the run. Please retry.'; }
      }
      launches.current.delete(launch.id); refreshPendingTasks();
      if (active.current) setHistoryVersion(value => value + 1);
      // Launches own their upload and stop state. Switching the workspace only detaches its view.
      if (!isCurrent()) {
        if (active.current && launch.error) setNotice(`Could not stop background task: ${original.question}`);
        return;
      }
      runId.current = started.id; setSelectedId(started.id);
      setConfiguration(restoreConfiguration(started.configuration, original.configuration));
      retryRunId.current = started.id;
      if (!isRetry) {
        // Bind a submitted upload, but keep the last completed source for follow-ups until they succeed.
        if (original.file) restoreVideo(started.id, started);
        setContextMode(original.mode);
        setQuestion(current => current.trim() === original.question ? '' : current);
      }
      window.history.replaceState(null, '', `?run=${started.id}`);
      launching.current = null;
      if (cancelled) setStatus('cancelled');
      else { setStatus('running'); watchRun(started.id); }
      if (launch.error) setError(launch.error);
    } catch (e) {
      launch.stage = e instanceof DOMException && e.name === 'AbortError' ? 'cancelled' : 'failed';
      launch.error = launch.stage === 'failed' ? e instanceof Error ? e.message : 'Could not start the analysis.' : '';
      if (isCurrent()) { setStatus(launch.stage); if (launch.error) setError(launch.error); }
    } finally {
      launch.pending = false; refreshPendingTasks();
    }
  }
  async function cancel(mode: StopMode = 'cancel') {
    const version = workspaceVersion.current;
    const launch = launching.current;
    if (launch?.pending) { if (mode === 'cancel') { launch.stopped = true; launch.controller.abort(); } return; }
    const id = runId.current;
    if (!id || stopRequests.current.has(id)) return;
    stopRequests.current.add(id); setStopPendingId(id);
    try {
      const response = await api(`/runs/${id}/${mode}`, { method: 'POST' });
      if (!active.current || workspaceVersion.current !== version) return;
      if (mode !== 'cancel') {
        if (response.finish_requested) setFinishingRunId(id);
        if (response.answer_now_requested) setView(current => ({ ...current, answerNowReady: false, answerNowRequested: true }));
      } else if (response.status === 'cancelled') { endWatch(); setStatus('cancelled'); }
    } catch (e) {
      if (active.current && workspaceVersion.current === version) setError(e instanceof Error ? e.message : 'Could not stop the run. Please retry.');
    } finally {
      stopRequests.current.delete(id);
      if (active.current) setStopPendingId(current => current === id ? '' : current);
    }
  }
  function refreshPendingTasks() {
    if (active.current) setPendingTasks(Array.from(launches.current.values(), ({ id, question, stage, upload }) => ({ id, question, stage, upload })));
  }
  function openPendingTask(id: string) {
    const launch = launches.current.get(id);
    if (!launch) return;
    workspaceVersion.current++;
    endWatch(); runId.current = ''; launching.current = launch; setSelectedId(id); setOpeningRun(false);
    const original = launch.original;
    setConfiguration(original.configuration);
    attempt.current = original; retryRunId.current = launch.retryId || ''; retryMode.current = original.mode; setCanRetry(!launch.pending);
    setEarlierTurns(original.previous); completedThread.current = original.previous;
    setView({ ...emptyResult(original.question), overviewStatus: original.mode === 'continue' ? 'reused' : 'waiting' });
    setQuestion(original.question); setFile(original.file); setSavedVideo(original.video); setContextMode(original.mode);
    setToolMode(restoreToolMode(original.toolMode)); retryToolMode.current = restoreToolMode(original.toolMode);
    setStatus(launch.stage === 'starting' ? 'running' : launch.stage); setUpload(launch.upload);
    setCanvasUrl(''); setElapsed(0); setPhase(''); setError(launch.error); followOutput.current = true;
    window.history.replaceState(null, '', window.location.pathname);
    if (mobile) setSidebarOpen(false);
  }
  function dismissPendingTask(id: string) {
    const launch = launches.current.get(id);
    if (!launch || launch.pending) return;
    if (launching.current === launch) newChat();
    launches.current.delete(id); refreshPendingTasks();
  }
  function newChat() {
    workspaceVersion.current++;
    setConfiguration(null);
    endWatch(); runId.current = ''; launching.current = null; setSelectedId(''); setOpeningRun(false);
    attempt.current = null; retryRunId.current = ''; setCanRetry(false);
    setView(emptyResult()); setEarlierTurns([]); completedThread.current = []; setQuestion(''); setFile(null); setSavedVideo(null); setContextMode(DEFAULT_CONTEXT_MODE); setStatus('idle');
    setToolMode('auto'); retryToolMode.current = 'auto';
    setCanvasUrl(''); setError(''); setPhase(''); setElapsed(0);
    window.history.replaceState(null, '', window.location.pathname);
    if (mobile) setSidebarOpen(false);
    requestAnimationFrame(() => document.getElementById('question')?.focus());
  }
  function closeSidebar() {
    setSidebarOpen(false);
    requestAnimationFrame(() => document.querySelector<HTMLButtonElement>('.sidebar-toggle')?.focus());
  }
  async function openRun(run: SavedRun) {
    const version = ++workspaceVersion.current;
    setConfiguration(null);
    endWatch(); runId.current = run.id; launching.current = null; setSelectedId(run.id);
    attempt.current = null; retryRunId.current = ''; setCanRetry(false);
    setError(''); setQuestion(''); setFile(null); setSavedVideo(null); setContextMode(DEFAULT_CONTEXT_MODE); setCanvasUrl('');
    setToolMode('auto'); retryToolMode.current = 'auto';
    setView(emptyResult(run.question)); setEarlierTurns([]); completedThread.current = []; setStatus('idle'); setOpeningRun(true);
    setElapsed(0); setPhase('');
    if (mobile) setSidebarOpen(false);
    window.history.replaceState(null, '', run.run_url);
    try {
      const response = await api(`/runs/${run.id}`);
      if (!active.current || workspaceVersion.current !== version) return;
      if (response.status === 'completed') {
        restoreConversation(response, run.id);
        setStatus('completed'); followOutput.current = false;
        if (thread.current) thread.current.scrollTop = 0;
      } else {
        setStatus(response.status); followOutput.current = true;
        watchRun(run.id, true);
      }
    } catch (reason) {
      if (!active.current || workspaceVersion.current !== version) return;
      setStatus('failed'); setError(reason instanceof Error ? reason.message : 'Could not open this analysis.');
    } finally {
      if (active.current && workspaceVersion.current === version) setOpeningRun(false);
    }
  }
  async function changeHistory(run: SavedRun, action: 'delete' | 'restore' | 'purge' = 'delete') {
    if (busy || historyMutation.current) throw new Error('Please wait for the current operation to finish.');
    historyMutation.current = true; setHistoryPending(run.id);
    try {
      await api(action === 'purge' ? `/trash/${run.id}` : `/runs/${run.id}${action === 'restore' ? '/restore' : ''}`, { method: action === 'restore' ? 'POST' : 'DELETE' });
      setHistoryVersion(value => value + 1);
      if (action === 'purge') {
        setLastDeleted(current => current?.id === run.id ? null : current);
        setNotice('Analysis permanently deleted');
      } else if (action === 'restore') {
        setLastDeleted(current => current?.id === run.id ? null : current);
        setNotice('Analysis restored');
      } else {
        if (runId.current === run.id || savedVideo?.runId === run.id || completedThread.current.some(turn => turn.id === run.id)) newChat();
        if (mobile && sidebarOpen) closeSidebar();
        setLastDeleted(run); setNotice('');
      }
    } finally {
      historyMutation.current = false; setHistoryPending('');
    }
  }
  function changeWorkspaceHistory(run: SavedRun, action: 'delete' | 'restore' = 'delete') {
    const version = workspaceVersion.current;
    void changeHistory(run, action).catch(reason => {
      if (active.current && workspaceVersion.current === version) setError(reason instanceof Error ? reason.message : 'Could not update history.');
    });
  }
  return <>
    <a className="skip-link" href="#workspace">Skip To Workspace</a>
    <div className={`chat-shell ${sidebarOpen ? 'sidebar-open' : ''}`}>
      <Sidebar open={sidebarOpen} mobile={mobile} busy={busy} selectedId={selectedId} refreshKey={`${status}:${selectedId}:${historyVersion}`} pendingId={historyPending} onDelete={changeWorkspaceHistory} pendingTasks={pendingTasks} onSelectPending={openPendingTask} onDismissPending={dismissPendingTask} onClose={closeSidebar} onNew={newChat} onHistory={() => { if (mobile) setSidebarOpen(false); setHistoryOpen(true); }} onSettings={() => { if (mobile) setSidebarOpen(false); setSettingsOpen(true); }} onSelect={openRun}/>
      <main id="workspace" className={`chat-main ${hasThread ? 'has-thread' : 'is-empty'}`}>
        {hasThread && <h1 className="sr-only">Videopus Workspace</h1>}
        {!sidebarOpen && <button className="chat-icon sidebar-toggle" onClick={() => setSidebarOpen(true)} aria-label="Open Sidebar" aria-controls="sidebar" aria-expanded={false} title="Open Sidebar"><Icon name="sidebar" size={20}/></button>}
        <div className="chat-thread" ref={thread} onScroll={event => { const element = event.currentTarget; followOutput.current = element.scrollHeight - element.scrollTop - element.clientHeight < 100; }}>
          <div className="chat-thread-content">
            {earlierTurns.map((turn, index) => <section className="conversation-turn" key={turn.id} aria-label={`Question ${index + 1}`}><h2 className="turn-heading"><span>{String(index + 1).padStart(2, '0')}</span>{turn.view.question}</h2><Results view={turn.view} status="completed" phase="" elapsed={0} canvasUrl=""/></section>)}
            <section className="conversation-turn" aria-label={hasThread ? `Question ${earlierTurns.length + 1}` : undefined}>{earlierTurns.length > 0 && <h2 className="turn-heading"><span>{String(earlierTurns.length + 1).padStart(2, '0')}</span>{view.question}</h2>}<Results view={view} status={status} finishRequested={finishRequested} phase={phase} elapsed={elapsed} canvasUrl={canvasUrl} onRetry={canRetry && !busy ? retry : undefined}/></section>
          </div>
        </div>
        <div className="composer-dock">
          {error && <div className="page-error" role="alert"><Icon name="info"/><span>{error}</span><button className="icon-button" onClick={() => setError('')} aria-label="Dismiss Error"><Icon name="close" size={16}/></button></div>}
          <TaskInput welcome={!hasThread} toolMode={toolMode} onToolMode={setToolMode} question={question} setQuestion={setQuestion} file={file} setFile={setFile} savedVideo={savedVideo} contextMode={contextMode} onContextMode={setContextMode} profiles={profiles} configuration={configuration} onSelectConfiguration={chooseConfiguration} onSettings={() => setSettingsOpen(true)} onSubmit={submit} onCancel={cancel} runKey={selectedId} canAnswerNow={!!view.answerNowReady} answerNowRequested={!!view.answerNowRequested} canFinish={status === 'running' && !!selectedId && !selectedId.startsWith('pending-')} finishRequested={finishRequested} stopPending={!!selectedId && stopPendingId === selectedId} status={status} upload={upload} onError={setError} loading={openingRun}/>
        </div>
      </main>
      {settingsOpen && <Suspense fallback={<div className="loading-toast" role="status">Opening settings…</div>}><SettingsPanel profiles={profiles} onClose={() => setSettingsOpen(false)} onSave={async value => {
        const saved = await persistProfileCredentials(value, profiles);
        setProfiles(saved);
        setNotice(saved.pendingCredentialDeletes?.length ? 'Configurations saved. Save again to retry removing old encrypted keys.' : 'API configurations saved');
      }}/></Suspense>}
      {historyOpen && <Suspense fallback={<div className="loading-toast" role="status">Opening history…</div>}><HistoryPanel onClose={() => setHistoryOpen(false)} refreshKey={`${status}:${selectedId}:${historyVersion}`} pendingId={historyPending} busy={busy} onDelete={run => changeHistory(run)} onRestore={run => changeHistory(run, 'restore')} onPurge={run => changeHistory(run, 'purge')} lastDeleted={lastDeleted}/></Suspense>}
      {lastDeleted && !historyOpen ? <div className="toast history-undo" role="status"><span>Analysis moved to Trash</span><button className="text-button" disabled={!!historyPending || busy} onClick={() => changeWorkspaceHistory(lastDeleted, 'restore')}>Undo</button><button className="icon-button" onClick={() => setLastDeleted(null)} aria-label="Dismiss Notification"><Icon name="close" size={15}/></button></div> : notice && <div className="toast" role="status"><Icon name="check" size={16}/><span>{notice}</span></div>}
    </div>
  </>;
}
