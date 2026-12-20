import { useEffect, useId, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import type { Preview, RangeView, ResultView } from '../lib/trajectory';
import { flatten, safeImageUrl, spanLabel, timeLabel } from '../lib/trajectory';
import type { TaskState } from './TaskInput';
import Icon from './Icon';
import Modal from './Modal';

function Chevron() { return <svg className="record-chevron" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg>; }
function caption(item: Preview) {
  const times = flatten(item.timestamps);
  return item.reference || (times.length > 1 ? `${timeLabel(times[0]).replace(' s', '')}-${timeLabel(times.at(-1))}` : timeLabel(times[0] ?? item.start));
}
type OpenImage = (items: Preview[], index: number) => void;
function ImageButton({ item, onClick, className = '', onSize }: { item: Preview; onClick: () => void; className?: string; onSize?: (size: string) => void }) {
  const src = safeImageUrl(item.image_url);
  return <button className={`evidence-link ${className}`} onClick={onClick} disabled={!src} aria-label={`Enlarge ${caption(item)}`}>
    {src ? <img src={src} alt={`Sampled visual input at ${caption(item)}.`} loading="lazy" onLoad={e => onSize?.(`${e.currentTarget.naturalWidth} × ${e.currentTarget.naturalHeight} px`)} /> : <span className="unavailable-image">Image not included in this record</span>}
    <span className="evidence-expand"><Icon name="expand" size={13}/></span>
  </button>;
}

// Preserve the reference's shallow image deck and independent evidence gallery.
function InputStack({ items, onOpen, modalOpen }: { items: Preview[]; onOpen: OpenImage; modalOpen: boolean }) {
  const [index, setIndex] = useState(0);
  const [dimensions, setDimensions] = useState('');
  const [paused, setPaused] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const [visible, setVisible] = useState(false);
  const [interacting, setInteracting] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const observer = new IntersectionObserver(entries => setVisible(entries[0]?.isIntersecting || false));
    if (root.current) observer.observe(root.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (paused || !visible || interacting || modalOpen || items.length < 2) return;
    const timer = setInterval(() => { if (!document.hidden) setIndex(value => (value + 1) % items.length); }, 2200);
    return () => clearInterval(timer);
  }, [paused, visible, interacting, modalOpen, items.length]);
  const selected = Math.min(index, Math.max(0, items.length - 1));
  const item = items[selected];
  if (!item) return <p className="trace-empty">No sampled images are attached to this record.</p>;
  const frameCount = items.reduce((sum, preview) => sum + flatten(preview.timestamps).length, 0);
  const hasGrids = items.some(preview => flatten(preview.timestamps).length > 1);
  return <div className="input-stack" ref={root} onMouseEnter={() => setInteracting(true)} onMouseLeave={() => setInteracting(false)} onFocus={() => setInteracting(true)} onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setInteracting(false); }}>
    <div className="stack-label"><span>Sampled Visual Inputs</span><span>{items.length} {hasGrids ? 'Input Grids' : 'Frames'}{frameCount > items.length && ` · ${frameCount} Frames`}{dimensions && ` · ${dimensions}`}</span></div>
    <div className="stack-deck">
      {items.length > 2 && safeImageUrl(items[(selected + 2) % items.length].image_url) && <img className="stack-rear stack-rear-far" src={safeImageUrl(items[(selected + 2) % items.length].image_url)} alt="" aria-hidden="true" loading="lazy" />}
      {items.length > 1 && safeImageUrl(items[(selected + 1) % items.length].image_url) && <img className="stack-rear stack-rear-near" src={safeImageUrl(items[(selected + 1) % items.length].image_url)} alt="" aria-hidden="true" loading="lazy" />}
      <ImageButton item={item} className="stack-front" onSize={setDimensions} onClick={() => onOpen(items, selected)}/>
    </div>
    <div className="stack-caption"><span>{caption(item)}</span><span className="stack-position">{String(selected + 1).padStart(2, '0')} / {String(items.length).padStart(2, '0')}</span></div>
    {items.length > 1 && <div className="stack-controls"><button aria-label="Previous Input Image" onClick={() => { setIndex((selected + items.length - 1) % items.length); setPaused(true); }}><Icon name="chevron" size={14} style={{ transform: 'rotate(90deg)' }}/></button><input className="stack-seek" type="range" min="0" max={items.length - 1} value={selected} aria-label="Input Image Position" aria-valuetext={`Image ${selected + 1} of ${items.length}, ${caption(item)}`} style={{ '--stack-progress': `${selected / (items.length - 1) * 100}%` } as CSSProperties} onChange={e => { setIndex(Number(e.target.value)); setPaused(true); }}/><button aria-label="Next Input Image" onClick={() => { setIndex((selected + 1) % items.length); setPaused(true); }}><Icon name="chevron" size={14} style={{ transform: 'rotate(-90deg)' }}/></button><button className="stack-play" aria-label={paused ? 'Start Automatic Image Switching' : 'Pause Automatic Image Switching'} onClick={() => setPaused(!paused)}>{paused ? 'Play' : 'Pause'}</button></div>}
  </div>;
}

function ReturnedGallery({ items, onOpen }: { items: Preview[]; onOpen: OpenImage }) {
  return <div className="returned-gallery">{items.map((item, i) => <figure className="trace-image" key={i}><ImageButton item={item} onClick={() => onOpen(items, i)}/><figcaption>{caption(item)}{item.reconstructed && ' · Reconstructed'}</figcaption></figure>)}</div>;
}
function OutputFields({ text }: { text: string }) {
  const matches = [...text.matchAll(/^\s*(?:#+\s*)?(Evidence|Key Evidence|Confidence|Evidence Frames):\s*/gim)];
  if (!matches.length) return <div className="output-field"><h6>Evidence</h6><p className="preserve-text">{text}</p></div>;
  return <>{matches.filter(m => m[1].toLowerCase() !== 'evidence frames').map((match, i) => {
    const originalIndex = matches.indexOf(match);
    const body = text.slice(match.index! + match[0].length, matches[originalIndex + 1]?.index ?? text.length).trim();
    return <div className="output-field" key={i}><h6>{match[1].toLowerCase() === 'confidence' ? 'Reported Confidence' : 'Evidence'}</h6><p className="preserve-text">{body}</p></div>;
  })}</>;
}

function Inspection({ range, busy, expanded, onToggle, onOpen, modalOpen }: { range: RangeView; busy: boolean; expanded: boolean; onToggle: () => void; onOpen: OpenImage; modalOpen: boolean }) {
  const summary = range.status === 'completed' ? (range.output.replace(/^Evidence\s*:\s*/i, '').split(/\n/)[0] || 'Inspection complete.') : busy ? (range.status === 'running' ? 'Inspection in progress' : 'Waiting to inspect') : 'Inspection incomplete';
  return <details className="trace-record inspection-record" open={expanded}>
    <summary onClick={e => { e.preventDefault(); onToggle(); }}>
      <span className="inspection-summary"><span className="inspection-heading"><span className="inspection-identity">Executor</span><span className="inspection-meta"><span className="mode-label">{range.mode}</span><span className="inspection-range">{spanLabel(range).replace('–', '-')}</span></span><span className="context-label">Isolated Context</span></span><span className="summary-result live-summary">{busy && range.status === 'running' && <i className="spinner"/>}{summary}</span></span>
      <span className="inspection-toggle"><span>Details</span><Chevron/></span>
    </summary>
    {expanded && <div className="record-body"><section className="record-input"><h5>Instruction From Orchestrator</h5><p className="instruction-text">{range.query || 'No instruction was recorded.'}</p><InputStack items={range.inputs} onOpen={onOpen} modalOpen={modalOpen}/></section>
      <section className="record-reasoning"><h5>Reasoning</h5><div className={`record-response reasoning-content${range.reasoning ? '' : ' reasoning-empty'}`} tabIndex={0} role="region" aria-label="Executor Reasoning">{range.reasoning || (busy && range.status !== 'completed' ? 'Waiting for the API response.' : 'API did not return reasoning.')}</div></section>
      <section className="record-output"><div className="output-heading"><h5>Returned To Orchestrator</h5></div>{range.output ? <OutputFields text={range.output}/> : <p className="trace-empty">{busy ? 'Observations will appear when this Executor responds.' : 'No observations were returned.'}</p>}
        {range.evidence.length > 0 && <div className="output-field"><div className="output-heading returned-visual-heading"><h6>Returned Key Visuals</h6></div><ReturnedGallery items={range.evidence} onOpen={onOpen}/></div>}
      </section>
    </div>}
  </details>;
}
function OrchestratorReasoning({ reasoning, label, expanded, onToggle }: { reasoning: string; label: string; expanded: boolean; onToggle: () => void }) {
  return <details className="orchestrator-reasoning" open={expanded}>
    <summary aria-label={`Orchestrator Reasoning: ${label}`} onClick={event => { event.preventDefault(); onToggle(); }}><span><strong>Orchestrator</strong><span>Reasoning</span></span><Chevron/></summary>
    {expanded && <div className={`record-response reasoning-content${reasoning ? '' : ' reasoning-empty'}`} tabIndex={0} role="region" aria-label={`Orchestrator Reasoning: ${label}`}>{reasoning || 'API did not return reasoning.'}</div>}
  </details>;
}
function Decision({ answer, round }: { answer?: string; round?: ResultView['rounds'][number] }) {
  return <footer className={`orchestrator-decision ${answer ? 'final-decision' : ''}`} aria-label={`Orchestrator Decision: ${answer ? 'Answer' : round?.decision}`}><span className="decision-label">{answer ? 'Answer' : round?.decision}</span>{answer ? <div className="orchestration-answer"><strong>{answer}</strong></div> : <p>{round?.decisionText}</p>}</footer>;
}

const countFormat = new Intl.NumberFormat('en-US');
const countLabel = (value?: number) => value == null ? '—' : countFormat.format(value);
function durationLabel(seconds?: number) {
  if (seconds == null) return '—';
  const tenths = Math.round(seconds * 10);
  const minutes = Math.floor(tenths / 600);
  const remainder = (tenths % 600) / 10;
  return minutes ? `${minutes}m ${remainder}s` : `${remainder}s`;
}
function RunMetrics({ view }: { view: ResultView }) {
  return <dl className="run-metrics" aria-label="This Question's Usage">
    <div className="run-metric"><dt>Token Usage</dt><dd><strong>{countLabel(view.tokens)}</strong><span><span>Input {countLabel(view.inputTokens)}</span><span>Output {countLabel(view.outputTokens)}</span></span></dd></div>
    <div className="run-metric"><dt>Total Time</dt><dd><strong>{durationLabel(view.durationSeconds)}</strong><span><span>API {durationLabel(view.apiSeconds)}</span><span>Local {durationLabel(view.localSeconds)}</span></span></dd></div>
    <div className="run-metric"><dt>Cache Hit Rate</dt><dd><strong>{view.cacheHitRate == null ? '—' : `${(view.cacheHitRate * 100).toFixed(1)}%`}</strong><span>{view.cachedInputTokens == null || view.inputTokens == null ? 'Not Reported' : `${countLabel(view.cachedInputTokens)} / ${countLabel(view.inputTokens)} Input Tokens`}</span></dd></div>
  </dl>;
}

type Props = { view: ResultView; status: TaskState; finishRequested?: boolean; phase: string; elapsed: number; canvasUrl: string; onRetry?: () => void };
export default function Results({ view, status, finishRequested, phase, elapsed, canvasUrl, onRetry }: Props) {
  const traceId = useId();
  const [openRecords, setOpenRecords] = useState<Set<string>>(() => new Set());
  const [lightbox, setLightbox] = useState<{ items: Preview[]; index: number } | null>(null);
  useEffect(() => { setOpenRecords(new Set()); setLightbox(null); }, [view.question]);
  const busy = status === 'running' || status === 'uploading';
  const onOpen: OpenImage = (items, index) => setLightbox({ items, index });
  const toggle = (id: string) => setOpenRecords(prev => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const activeImage = lightbox?.items[lightbox.index];
  const stage = status === 'uploading' ? 'Uploading video' : phase === 'preparing_evidence' || view.answer ? 'Saving trajectory and canvas' : view.answerNowRequested ? 'Answering from previous evidence · Current round stopped' : finishRequested ? 'Finishing this round · Final answer requested' : view.rounds.some(r => r.ranges.some(item => item.status !== 'completed')) ? 'Executors are inspecting in parallel' : view.rounds.length ? 'Orchestrator is aggregating evidence' : view.overviewStatus === 'completed' || view.overviewStatus === 'reused' ? 'Orchestrator is planning next steps' : 'Building video context';
  if (!view.question && status === 'idle') return null;
  return <section className="results-panel examples" aria-label="Analysis Results">
    <article className="comparison-card videopus-trace" aria-label="Execution Trajectory">
      <details className="trace-record initial-input" open={openRecords.has('overview')}>
        <summary onClick={event => { event.preventDefault(); toggle('overview'); }}><span className="initial-input-content"><span className="initial-input-title">Initial Input</span><span className="initial-input-description">{view.overviewStatus === 'running' ? 'Sampling the full video…' : view.overviewStatus === 'reused' ? 'New Question · Existing Conversation Context' : 'Question and globally sampled frames'}</span></span><Chevron/></summary>
        {openRecords.has('overview') && <div className="record-body">
          <section className="record-input"><h5>Global Sampling · Initial Visual Input</h5>{view.overviewStatus === 'reused' ? <p>This question continues the existing API context without new global sampling.</p> : view.overview.length > 0 ? <InputStack items={view.overview} onOpen={onOpen} modalOpen={Boolean(lightbox)}/> : <p className="trace-empty">Sampled frames will appear as the video is processed.</p>}</section>
          <section className="initial-question"><h5>Question</h5><div className="record-response" tabIndex={0} role="region" aria-label="Initial Question">{view.question || 'Your Question will appear here when you start an analysis.'}</div>
            {!!view.previousTurns?.length && <details className="inherited-context"><summary>Previous Context · {view.previousTurns.length} {view.previousTurns.length === 1 ? 'Question' : 'Questions'}</summary><ol>{view.previousTurns.map((turn, index) => <li key={index}><p><strong>{turn.question}</strong></p><p>{turn.answer}</p></li>)}</ol></details>}
          </section>
          {(view.rounds[0]?.ranges.length ?? 0) > 0 && <section className="record-output"><h5>First Tool Calls</h5><p>{`Dispatch ${view.rounds[0].ranges.length} inspections at ${view.rounds[0].ranges.map(spanLabel).join(', ')}, each with its own instruction and isolated context.`}</p></section>}
        </div>}
      </details>
      {(busy || status === 'failed' || status === 'cancelled') && <div className={`run-status status-${status}`} role="status"><span>{busy ? <i className="spinner"/> : <Icon name="info" size={16}/>} {busy ? stage : status === 'failed' ? 'Run failed · Received evidence is preserved' : 'Run stopped · Received evidence is preserved'}</span><div className="run-status-actions"><time>{Math.floor(elapsed / 60).toString().padStart(2, '0')}:{Math.floor(elapsed % 60).toString().padStart(2, '0')}</time>{!busy && onRetry && <button className="retry-button" onClick={onRetry} title="Retry This Question"><Icon name="reset" size={14}/>Retry</button>}</div></div>}
      {busy && !view.rounds.length && <p className="trace-waiting">{view.overviewStatus === 'completed' ? 'Overview received. Waiting for the Orchestrator’s next step.' : 'Results will appear here as each stage completes.'}</p>}
      <div className="videopus-flow">{view.rounds.map((round, index) => <section className="orchestration-round" key={round.id} aria-labelledby={`${traceId}-round-${round.id}`}><header className="orchestration-heading"><h4 id={`${traceId}-round-${round.id}`}>Round {String(round.id).padStart(2, '0')}</h4></header><OrchestratorReasoning reasoning={round.reasoning} label={`Round ${round.id}`} expanded={openRecords.has(`orchestrator-${round.id}`)} onToggle={() => toggle(`orchestrator-${round.id}`)}/><div className="round-inspections" role="group" aria-label={`${round.ranges.length} interval inspections in separate contexts`}>{round.ranges.map(range => <Inspection key={range.id} range={range} busy={busy} expanded={openRecords.has(range.id)} onToggle={() => toggle(range.id)} onOpen={onOpen} modalOpen={Boolean(lightbox)}/>)}</div>{round.notice && <p className="round-notice">{round.notice}</p>}{index === view.rounds.length - 1 && view.answer ? <><OrchestratorReasoning reasoning={view.finalReasoning} label="Final Answer" expanded={openRecords.has('final-reasoning')} onToggle={() => toggle('final-reasoning')}/><Decision answer={view.answer}/></> : round.decision ? <Decision round={round}/> : null}</section>)}</div>
      {view.answer && !view.rounds.length && <div className="direct-answer"><OrchestratorReasoning reasoning={view.finalReasoning} label="Final Answer" expanded={openRecords.has('final-reasoning')} onToggle={() => toggle('final-reasoning')}/><Decision answer={view.answer}/></div>}
      {status === 'completed' && <RunMetrics view={view}/>}
      {status === 'completed' && onRetry && <div className="answer-actions"><button className="retry-button" onClick={onRetry} title="Regenerate This Answer"><Icon name="reset" size={14}/>Retry</button></div>}
    </article>
    {canvasUrl && <div className="canvas-footer"><div><strong>Trajectory Canvas</strong><p>Explore the complete trajectory and evidence on a zoomable canvas.</p></div><a className="button" href={canvasUrl} target="_blank" rel="noopener noreferrer">Open Trajectory Canvas<Icon name="arrow" size={16}/></a></div>}
    {lightbox && activeImage && <Modal title={`Evidence Image · ${lightbox.index + 1} / ${lightbox.items.length}`} onClose={() => setLightbox(null)} wide><div className="lightbox-content"><img src={safeImageUrl(activeImage.image_url)} alt={`Evidence Image ${caption(activeImage)}`}/><p>{caption(activeImage)}{activeImage.reconstructed ? ' · Reconstructed from the source video' : ''}</p></div><footer className="modal-footer"><button className="button" disabled={lightbox.index === 0} onClick={() => setLightbox({ ...lightbox, index: lightbox.index - 1 })}>Previous</button><span className="helper">Original Image</span><button className="button" disabled={lightbox.index === lightbox.items.length - 1} onClick={() => setLightbox({ ...lightbox, index: lightbox.index + 1 })}>Next</button></footer></Modal>}
  </section>;
}
