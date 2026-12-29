import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react'

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type="hidden"]),select:not([disabled]),textarea:not([disabled]),[tabindex="0"]'

/**
 * HMS-R039: the one pop-up window. The keyboard moves into it when it opens, stays in it, and goes back to where it
 * was when it closes. Escape closes it, and so does a click outside with `closeOnBackdrop`; neither does once
 * something was typed, so that a slip does not lose it (`guardTyping={false}`: the caller asks first itself).
 * Put `data-autofocus` or `autoFocus` on the control to start on; otherwise the window itself is focused.
 */
export default function Dialog({ label, alert = false, onClose, closeOnBackdrop = false, guardTyping = true, overlayClass = 'z-50 bg-black/40', className = '', children }: {
  label: string
  /** For a warning that must be answered. */
  alert?: boolean
  /** Leave out while it must not be closed, such as during a save. */
  onClose?: () => void
  closeOnBackdrop?: boolean
  guardTyping?: boolean
  overlayClass?: string
  className?: string
  children: ReactNode
}) {
  const panel = useRef<HTMLDivElement>(null)
  const typed = useRef(false)

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    const own = panel.current
    if (own && !own.contains(before)) (own.querySelector<HTMLElement>('[data-autofocus]') ?? own).focus()
    return () => { if (before?.isConnected && !own?.contains(before)) before.focus() }
  }, [])

  const tryClose = () => { if (!guardTyping || !typed.current) onClose?.() }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.stopPropagation()   // a window opened from another one closes alone
      if (!event.defaultPrevented) tryClose()
    } else if (event.key === 'Tab') {
      event.stopPropagation()
      const stops = [...(panel.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])].filter(el => el.tabIndex >= 0)
      if (!stops.length) { event.preventDefault(); return }
      const [first, last] = [stops[0], stops[stops.length - 1]]
      const at = document.activeElement
      if (event.shiftKey && (at === first || at === panel.current)) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && at === last) { event.preventDefault(); first.focus() }
    }
  }

  return (
    <div className={`fixed inset-0 !m-0 flex items-center justify-center p-4 ${overlayClass}`}
      onClick={event => { event.stopPropagation(); if (closeOnBackdrop && event.target === event.currentTarget) tryClose() }}>
      <div ref={panel} role={alert ? 'alertdialog' : 'dialog'} aria-modal="true" aria-label={label} tabIndex={-1} onKeyDown={onKeyDown}
        onInput={() => { typed.current = true }} className={`focus:outline-none ${className}`}>
        {children}
      </div>
    </div>
  )
}
