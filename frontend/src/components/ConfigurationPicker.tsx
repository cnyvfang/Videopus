import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { ProfileStore } from '../lib/profiles';
import type { RunConfiguration } from '../lib/runConfiguration';
import { effectiveAgentValue } from '../lib/settings';
import type { Settings } from '../lib/settings';
import Icon from './Icon';
import '../configuration-picker.css';

function modelSummary(settings: Settings) {
  const orchestrator = String(effectiveAgentValue(settings, 'main_agent', 'model_name') || 'Not Set');
  const executor = String(effectiveAgentValue(settings, 'sub_agent', 'model_name') || 'Not Set');
  return orchestrator === executor ? orchestrator === 'Not Set' ? 'Models Not Set' : orchestrator : `Orchestrator: ${orchestrator} · Executor: ${executor}`;
}

type Props = { profiles: ProfileStore; configuration: RunConfiguration | null; disabled: boolean; onSelect: (profileId: string) => void; onSettings: () => void };
export default function ConfigurationPicker({ profiles, configuration, disabled, onSelect, onSettings }: Props) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ left: 16, bottom: 16, maxHeight: 360, width: 320 });
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const active = profiles.profiles.find(profile => profile.id === profiles.activeId);
  const name = configuration?.name || active?.name || 'Configuration';
  function close() { setOpen(false); trigger.current?.focus(); }
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = trigger.current!.getBoundingClientRect();
      const width = Math.min(320, innerWidth - 32);
      setPosition({ left: Math.max(16, Math.min(rect.left, innerWidth - width - 16)), bottom: innerHeight - rect.top + 8, maxHeight: Math.max(120, rect.top - 24), width });
    };
    place(); window.addEventListener('resize', place);
    (menu.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]') || menu.current?.querySelector<HTMLButtonElement>('[role="menuitem"]'))?.focus();
    return () => window.removeEventListener('resize', place);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => { if (!menu.current?.contains(event.target as Node) && !trigger.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);
  return <>
    <button ref={trigger} type="button" className={`composer-configuration${configuration ? ' is-locked' : ''}`} aria-label={configuration ? `Configuration: ${name} (locked)` : `Choose Configuration: ${name}`} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(value => !value)} onKeyDown={event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); setOpen(true); }
    }} disabled={disabled} title={configuration ? `${name} · Fixed for this conversation. Start a new task to choose another configuration.` : active ? `${active.name} · ${modelSummary(active.settings)}` : 'Choose A Configuration'}><Icon name="configuration" size={15}/><span>{name}</span><Icon name={configuration ? 'lock' : 'chevron'} size={12}/></button>
    {open && createPortal(<div ref={menu} role="menu" aria-label="Configurations" className="configuration-menu" style={position} onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
      if (event.key === 'Tab') { setOpen(false); trigger.current?.focus(); }
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        event.preventDefault();
        const items = Array.from(menu.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]') || []);
        const current = items.indexOf(document.activeElement as HTMLButtonElement);
        const index = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
        items[index]?.focus();
      }
    }}>
      <h3>Configurations</h3>
      <div className="configuration-menu-scroll">{profiles.profiles.map(item => <button key={item.id} type="button" role="menuitemradio" aria-checked={item.id === profiles.activeId} className="configuration-menu-row" onClick={() => { onSelect(item.id); close(); }}>
        <Icon name="configuration" size={16}/><span><strong>{item.name}</strong><small>{modelSummary(item.settings)}</small></span><span className="configuration-menu-check">{item.id === profiles.activeId && <Icon name="check" size={16}/>}</span>
      </button>)}{!profiles.profiles.length && <p className="configuration-menu-empty">Add A Configuration In API Settings.</p>}</div>
      <button type="button" role="menuitem" className="configuration-menu-manage" onClick={() => { close(); onSettings(); }}><Icon name="settings" size={16}/>Manage Configurations</button>
    </div>, document.body)}
  </>;
}
