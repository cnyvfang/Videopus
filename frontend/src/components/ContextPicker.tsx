import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { ContextMode } from '../lib/conversation';
import { DEFAULT_CONTEXT_MODE } from '../lib/conversation';
import Icon from './Icon';

const choices = [
  { value: 'continue', label: 'Continue Context', icon: 'conversation', description: 'Continue this conversation with its existing context.' },
  { value: 'fresh', label: 'Fresh Context', icon: 'reset', description: 'Ask about this video independently.' },
] as const;

export default function ContextPicker({ value, onChange, disabled }: {
  value: ContextMode; onChange: (mode: ContextMode) => void; disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ left: 16, bottom: 16, width: 292, maxHeight: 300 });
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const selected = choices.find(choice => choice.value === value)!;
  function close() { setOpen(false); trigger.current?.focus(); }
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = trigger.current!.getBoundingClientRect();
      const width = Math.min(292, innerWidth - 32);
      setPosition({ left: Math.max(16, Math.min(rect.left, innerWidth - width - 16)),
        bottom: innerHeight - rect.top + 8, width, maxHeight: Math.max(120, rect.top - 24) });
    };
    place(); window.addEventListener('resize', place);
    menu.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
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
  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);
  return <>
    <button type="button" ref={trigger} className={`context-trigger ${value === 'continue' ? 'is-continuing' : ''}`}
      disabled={disabled} aria-label={`Question Context: ${selected.label}`} aria-haspopup="menu" aria-expanded={open}
      title={selected.description} onClick={() => setOpen(current => !current)} onKeyDown={event => {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); setOpen(true); }
      }}><Icon name={selected.icon} size={15}/><span>{selected.label}</span><Icon name="chevron" size={12}/></button>
    {open && createPortal(<div ref={menu} className="context-menu" role="menu" aria-label="Question Context" style={position} onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); close(); }
      if (event.key === 'Tab') { setOpen(false); trigger.current?.focus(); }
      const items = Array.from(menu.current?.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]') || []);
      const current = items.indexOf(document.activeElement as HTMLButtonElement);
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        event.preventDefault();
        const index = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
        items[index]?.focus();
      }
    }}>
      <p className="context-menu-heading">Context For This Question</p>
      {choices.map(choice => <button key={choice.value} type="button" role="menuitemradio" aria-checked={value === choice.value}
        className="context-menu-option" onClick={() => { onChange(choice.value); close(); }}>
        <span className="context-option-icon"><Icon name={choice.icon} size={16}/></span>
        <span className="context-option-copy"><span className="context-option-title">{choice.label}{choice.value === DEFAULT_CONTEXT_MODE && <small>Default</small>}</span><span className="context-option-description">{choice.description}</span></span>
        <span className="context-option-check">{value === choice.value && <Icon name="check" size={16}/>}</span>
      </button>)}
    </div>, document.body)}
  </>;
}
