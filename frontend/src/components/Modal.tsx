import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import Icon from './Icon';

export default function Modal({ title, onClose, onRequestClose = onClose, closing = false, children, wide = false, className = '' }: { title: string; onClose: () => void; onRequestClose?: () => void; closing?: boolean; children: ReactNode; wide?: boolean; className?: string }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const focused = document.activeElement as HTMLElement | null;
    const dialog = ref.current!;
    dialog.showModal();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { dialog.close(); document.body.style.overflow = overflow; focused?.focus(); };
  }, []);
  useEffect(() => {
    if (!closing) return;
    let cancelled = false;
    // Keep the dialog modal through its exit animation; the backdrop uses the same duration.
    // With reduced motion there are no animations, so closing completes immediately.
    void Promise.allSettled(ref.current!.getAnimations().map(animation => animation.finished)).then(() => {
      if (!cancelled) onClose();
    });
    return () => { cancelled = true; };
  }, [closing, onClose]);
  const requestClose = () => { if (!closing) onRequestClose(); };
  return <dialog ref={ref} className={`${wide ? 'modal lightbox' : 'modal settings-modal'} ${className}`} data-closing={closing || undefined} onCancel={e => { e.preventDefault(); requestClose(); }} onClick={e => { if (e.target === ref.current) { const box = ref.current!.getBoundingClientRect(); if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) requestClose(); } }} aria-labelledby="dialog-title">
    <header className="modal-header"><h2 id="dialog-title">{title}</h2><button className="icon-button" onClick={requestClose} disabled={closing} aria-label="Close"><Icon name="close" /></button></header>
    {children}
  </dialog>;
}
