import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Icon from './Icon';

export type StopMode = 'cancel' | 'finish' | 'answer-now';

export default function StopMenu({ onStop, canFinish, canAnswerNow, answerNowRequested, finishRequested, pending }: {
  onStop: (mode: StopMode) => void; canFinish: boolean; canAnswerNow: boolean; answerNowRequested: boolean; finishRequested: boolean; pending: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ left: 16, bottom: 16, width: 320, maxHeight: 300 });
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  function close() { setOpen(false); trigger.current?.focus(); }
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = trigger.current!.getBoundingClientRect();
      const width = Math.min(320, innerWidth - 32);
      setPosition({ left: Math.max(16, Math.min(rect.right - width, innerWidth - width - 16)),
        bottom: innerHeight - rect.top + 8, width, maxHeight: Math.max(120, rect.top - 24) });
    };
    place(); window.addEventListener('resize', place);
    menu.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus();
    return () => window.removeEventListener('resize', place);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!menu.current?.contains(event.target as Node) && !trigger.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  function choose(mode: StopMode) { close(); onStop(mode); }
  return <>
    <button ref={trigger} type="button" className="composer-send" aria-label="Stop Analysis" title="Stop Options"
      aria-haspopup="menu" aria-expanded={open} disabled={pending}
      onClick={event => { event.preventDefault(); setOpen(value => !value); }}
      onKeyDown={event => { if (['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); setOpen(true); } }}>
      {pending ? <i className="spinner"/> : <Icon name="stop" size={16}/>}
    </button>
    {open && createPortal(<div ref={menu} className="context-menu stop-menu" role="menu" aria-label="Stop Options" style={position}
      onKeyDown={event => {
        if (event.key === 'Escape') { event.preventDefault(); close(); }
        if (event.key === 'Tab') { setOpen(false); trigger.current?.focus(); }
        const items = Array.from(menu.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') || []);
        const current = items.indexOf(document.activeElement as HTMLButtonElement);
        if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
          event.preventDefault();
          const index = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
          items[index]?.focus();
        }
      }}>
      <p className="context-menu-heading">Stop Analysis</p>
      <button type="button" role="menuitem" className="context-menu-option" onClick={() => choose('cancel')}>
        <span className="context-option-icon"><Icon name="stop" size={16}/></span>
        <span className="context-option-copy"><span className="context-option-title">Stop Completely</span><span className="context-option-description">Stop without an answer.</span></span>
      </button>
      <button type="button" role="menuitem" className="context-menu-option" disabled={!canAnswerNow || answerNowRequested} onClick={() => choose('answer-now')}>
        <span className="context-option-icon"><Icon name="send" size={16}/></span>
        <span className="context-option-copy"><span className="context-option-title">Answer Using Previous Evidence</span><span className="context-option-description">{answerNowRequested ? 'Answering from earlier evidence.' : canAnswerNow ? 'Stop this round; use earlier evidence.' : 'Preparing video context.'}</span></span>
      </button>
      <button type="button" role="menuitem" className="context-menu-option" disabled={!canFinish || finishRequested} onClick={() => choose('finish')}>
        <span className="context-option-icon"><Icon name="check" size={16}/></span>
        <span className="context-option-copy"><span className="context-option-title">Answer After This Aggregate</span><span className="context-option-description">{finishRequested ? 'Answer requested.' : canFinish ? 'Finish this round, then answer.' : 'Available after analysis starts.'}</span></span>
      </button>
    </div>, document.body)}
  </>;
}
