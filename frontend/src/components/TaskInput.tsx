import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { ProfileStore } from '../lib/profiles';
import type { RunConfiguration } from '../lib/runConfiguration';
import ConfigurationPicker from './ConfigurationPicker';
import ContextPicker from './ContextPicker';
import StopMenu from './StopMenu';
import type { StopMode } from './StopMenu';
import Icon from './Icon';
import { TaskWelcome } from './TaskWelcome';
import type { ContextMode, TaskVideo } from '../lib/conversation';
import { TOOL_MODES, toolModePlaceholder } from '../lib/toolMode';
import type { ToolMode } from '../lib/toolMode';

export type TaskState = 'idle' | 'uploading' | 'running' | 'completed' | 'failed' | 'cancelled';
type Props = { welcome: boolean; toolMode: ToolMode; onToolMode: (mode: ToolMode) => void; question: string; setQuestion: (value: string) => void; file: File | null; setFile: (file: File | null) => void; savedVideo: TaskVideo | null; contextMode: ContextMode; onContextMode: (mode: ContextMode) => void; profiles: ProfileStore; configuration: RunConfiguration | null; onSelectConfiguration: (profileId: string) => void; onSettings: () => void; onSubmit: () => void; onCancel: (mode?: StopMode) => void; runKey: string; canFinish: boolean; canAnswerNow: boolean; answerNowRequested: boolean; finishRequested: boolean; stopPending: boolean; status: TaskState; upload: number; onError: (error: string) => void; loading: boolean; };
function resizeTextarea(element: HTMLTextAreaElement) {
  element.style.height = 'auto';
  element.style.height = `${Math.min(element.scrollHeight, 180)}px`;
}
export default function TaskInput({ welcome, toolMode, onToolMode, question, setQuestion, file, setFile, savedVideo, contextMode, onContextMode, profiles, configuration, onSelectConfiguration, onSettings, onSubmit, onCancel, runKey, canFinish, canAnswerNow, answerNowRequested, finishRequested, stopPending, status, upload, onError, loading }: Props) {
  const [dragging, setDragging] = useState(false);
  const [url, setUrl] = useState('');
  const [preview, setPreview] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const dragDepth = useRef(0);
  const busy = loading || status === 'running' || status === 'uploading';
  const videoLocked = !welcome || !!savedVideo;
  const video = file || savedVideo;
  const continuing = !!savedVideo && !file && contextMode === 'continue';
  const placeholder = toolModePlaceholder(toolMode, continuing);
  useEffect(() => {
    setPreview(false);
    if (!file) { setUrl(''); return; }
    const object = URL.createObjectURL(file); setUrl(object);
    return () => URL.revokeObjectURL(object);
  }, [file]);
  useEffect(() => setPreview(false), [savedVideo?.runId]);
  useEffect(() => {
    const element = textarea.current;
    if (element) resizeTextarea(element);
  }, [question, status, welcome, placeholder]);
  useEffect(() => {
    const element = textarea.current;
    if (!element) return;
    let width = element.getBoundingClientRect().width;
    const observer = new ResizeObserver(() => {
      const nextWidth = element.getBoundingClientRect().width;
      if (nextWidth !== width) { width = nextWidth; resizeTextarea(element); }
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  function choose(video?: File) {
    if (!video || busy || videoLocked) return;
    if (!/\.(mp4|mov|webm|mkv|avi|m4v)$/i.test(video.name)) { onError('Choose an MP4, MOV, WebM, MKV, AVI, or M4V video.'); return; }
    if (!video.size || video.size > 2 * 1024 ** 3) { onError('Choose a nonempty video up to 2 GB.'); return; }
    setFile(video); textarea.current?.focus();
  }
  function submit(event: FormEvent) { event.preventDefault(); onSubmit(); }
  return <>
    <TaskWelcome visible={welcome}/>
    <form className={`chat-composer ${dragging ? 'is-dragging' : ''}`} aria-label="Video Question" onSubmit={submit}
    onDragEnter={event => { event.preventDefault(); if (!busy && !videoLocked) { dragDepth.current++; setDragging(true); } }}
    onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = busy || videoLocked ? 'none' : 'copy'; }}
    onDragLeave={event => { event.preventDefault(); if (--dragDepth.current <= 0) { dragDepth.current = 0; setDragging(false); } }}
    onDrop={event => { event.preventDefault(); dragDepth.current = 0; setDragging(false); choose(event.dataTransfer.files[0]); }}>
    {!videoLocked && <input id="video-upload" type="file" accept="video/*,.mkv,.avi" hidden ref={fileInput} disabled={busy} onChange={event => { choose(event.target.files?.[0]); event.target.value = ''; }}/>}
    {video && <div className="composer-attachment">
      <button type="button" className="attachment-preview" onClick={() => setPreview(value => !value)} aria-expanded={preview} aria-label={`Preview ${video.name}`} title={file ? video.name : 'Video For This Conversation'}><span className="attachment-icon"><Icon name="video" size={16}/></span><span className="attachment-name">{video.name}</span>{file && <small className="attachment-meta">{(file.size / 1024 ** 2).toFixed(1)} MB</small>}</button>
      {file && !videoLocked && <button type="button" className="chat-icon" disabled={busy} onClick={() => setFile(null)} aria-label="Remove Video" title="Remove Video"><Icon name="close" size={16}/></button>}
    </div>}
    {video && preview && <video className="composer-video" src={file ? url : savedVideo?.url} controls preload="metadata" aria-label="Selected Video Preview"/>}
    <label className="sr-only" htmlFor="question">Your Question</label>
    <textarea id="question" ref={textarea} value={question} onChange={event => setQuestion(event.target.value)} placeholder={placeholder} rows={1} maxLength={20000} disabled={busy} onKeyDown={event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && !busy) { event.preventDefault(); onSubmit(); }
    }}/>
    <div className="composer-actions">
      <div className="composer-input-actions">
      {!videoLocked && <button type="button" className={`chat-icon attach-button ${!video ? 'has-label' : ''}`} onClick={() => fileInput.current?.click()} disabled={busy} aria-label={video ? 'Replace Video' : 'Add Video'} title={video ? 'Replace Video' : 'Add Video'}><Icon name="plus" size={!video ? 18 : 23}/>{!video && <span>Add Video</span>}</button>}
      {savedVideo && !file && <ContextPicker value={contextMode} onChange={onContextMode} disabled={busy}/>}
      <ConfigurationPicker profiles={profiles} configuration={configuration} onSelect={onSelectConfiguration} onSettings={onSettings} disabled={busy || !welcome || !!configuration}/>
      </div>
      <div className="composer-submit-actions">
        {status === 'uploading' && <span className="upload-progress" role="status">{upload}%</span>}
        <div className="composer-tool-mode">
          <span className="tool-mode-label">Tools</span>
          <div className="tool-mode-switch" role="group" aria-label="Tool Calls">
            {TOOL_MODES.map(option => <span className="tool-mode-option" key={option.value}>
              <button type="button" disabled={busy} aria-pressed={toolMode === option.value} aria-describedby={`tool-mode-${option.value}-hint`}
                onClick={() => { onToolMode(option.value); textarea.current?.focus(); }}>{option.label}</button>
              <span className="tool-mode-tooltip" role="tooltip" id={`tool-mode-${option.value}-hint`}>{option.suggestion}</span>
            </span>)}
          </div>
        </div>
        {loading ? <button type="button" className="composer-send" disabled aria-label="Loading Analysis"><i className="spinner"/></button> : status === 'running' ? <StopMenu key={runKey} onStop={onCancel} canFinish={canFinish} canAnswerNow={canAnswerNow} answerNowRequested={answerNowRequested} finishRequested={finishRequested} pending={stopPending}/> : busy ? <button type="button" className="composer-send" onClick={event => { event.preventDefault(); onCancel(); }} aria-label="Cancel Upload" title="Cancel Upload"><Icon name="stop" size={16}/></button> : <button type="submit" className="composer-send" disabled={!question.trim()} aria-label="Start Analysis" title="Start Analysis"><Icon name="send" size={20}/></button>}
      </div>
    </div>
    {dragging && <div className="composer-drop-overlay"><Icon name="upload" size={24}/><span>Drop your video here</span></div>}
    </form>
  </>;
}
