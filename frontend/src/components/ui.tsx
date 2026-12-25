import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Icon, Rings, type IconName } from './icons'

export type Tone = 'idle' | 'run' | 'need' | 'ok' | 'bad' | 'off' | 'mock'

export function Badge({ tone, icon, children }: { tone: Tone; icon?: IconName; children: ReactNode }) {
  return <span className={`badge b-${tone}`}>
    {icon && <Icon name={icon} className={tone === 'run' && icon === 'spinner' ? 'spin' : ''} />}
    {children}
  </span>
}

export function Note({ tone = 'info', icon, role, children, action }: {
  tone?: 'info' | 'bad' | 'warn'
  icon?: IconName
  role?: 'alert' | 'status'
  children: ReactNode
  action?: ReactNode
}) {
  const symbol: IconName = icon ?? (tone === 'info' ? 'info' : 'alert')
  return <div className={`note ${tone}`} role={role}>
    <Icon name={symbol} />
    <p>{children}</p>
    {action}
  </div>
}

/** A meter whose absent value is shown as a striped unknown state, never as 0. */
export function Bar({ value, label, hot = false }: { value: number | null; label: string; hot?: boolean }) {
  if (value === null) return <div className="bar na" aria-hidden="true" />
  const percent = Math.min(100, Math.max(0, value))
  return <div className={`bar${hot ? ' hot' : ''}`} role="meter" aria-label={label}
    aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
    <i style={{ width: `${percent}%` }} />
  </div>
}

export function Loading({ children }: { children: ReactNode }) {
  return <span className="ld" role="status"><Rings />{children}</span>
}

export function Skeleton({ lines = 3, tag = false }: { lines?: number; tag?: boolean }) {
  return <div className="lc skeleton" aria-hidden="true">
    {tag && <span className="k tag" />}
    <span className="k big" style={{ '--w': '62%' } as React.CSSProperties} />
    {Array.from({ length: lines }, (_, index) =>
      <span key={index} className="k" style={{ '--w': `${92 - index * 18}%` } as React.CSSProperties} />)}
  </div>
}

export function EmptyState({ icon, title, children }: { icon: IconName; title: string; children?: ReactNode }) {
  return <div className="state">
    <Icon name={icon} />
    <b>{title}</b>
    {children && <p>{children}</p>}
  </div>
}

/** Native modal dialog. Polling re-renders never close it; only the user or unmounting does. */
export function ConfirmDialog({ title, tone = 'fill', confirmLabel, cancelLabel = 'ยกเลิก', busy = false,
  confirmDisabled = false, onConfirm, onCancel, children }: {
  title: string
  tone?: 'fill' | 'bad' | 'stop'
  confirmLabel: string
  cancelLabel?: string
  busy?: boolean
  confirmDisabled?: boolean
  onConfirm: () => void
  onCancel: () => void
  children?: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const cancel = useRef(onCancel)
  cancel.current = onCancel
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (typeof dialog.showModal === 'function') {
      if (!dialog.open) dialog.showModal()
    } else dialog.setAttribute('open', '')
    return () => { if (dialog.open) dialog.close() }
  }, [])
  const titleId = useRef(`dlg-${Math.random().toString(36).slice(2)}`).current
  return <dialog ref={ref} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); if (!busy) cancel.current() }}>
    <h2 id={titleId}>{title}</h2>
    {children}
    <div className="two">
      <button type="button" className={`btn ${tone === 'stop' ? 'stop' : tone === 'bad' ? 'bad' : 'fill'}`}
        disabled={busy || confirmDisabled} onClick={onConfirm}>
        {busy ? 'กำลังส่งคำสั่ง…' : confirmLabel}
      </button>
      <button type="button" className="btn" disabled={busy} onClick={onCancel}>{cancelLabel}</button>
    </div>
  </dialog>
}

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches)
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const list = window.matchMedia(query)
    const update = () => setMatches(list.matches)
    update()
    list.addEventListener('change', update)
    return () => list.removeEventListener('change', update)
  }, [query])
  return matches
}
