import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { prescriptionService } from '@/services/clinicalService'
import { serverMessage } from '@/lib/serverMessage'

const KEEP_AFTER_MS = 2_000

interface Options<Form> {
  visitId: string
  /** False once the prescription is locked: amendments are saved with a reason, not kept as a draft. */
  enabled: boolean
  read: () => Form
  /** A text that changes only when something worth keeping changes. */
  keyOf: (form: Form) => string
  /** The key of the saved prescription, or of an empty form. */
  savedKey: () => string
}

/** HMS-R024: keeps what is typed on the prescription page on the server until it is saved as a prescription. */
export function usePrescriptionDraft<Form extends object>({ visitId, enabled, read, keyOf, savedKey }: Options<Form>) {
  const draft = useQuery({
    queryKey: ['prescription-draft', visitId], queryFn: () => prescriptionService.getDraft(visitId), enabled,
    staleTime: Infinity, gcTime: 0,
  })
  const [error, setError] = useState<string | null>(null)
  const [keptAt, setKeptAt] = useState<Date | null>(null)
  const stored = useRef<string | null>(null)       // key of the draft on the server; null when there is none
  const running = useRef<Promise<boolean> | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>()
  const saving = useRef<{ done: Promise<void>; finish: () => void } | null>(null)   // the prescription itself is being saved
  const latest = useRef({ enabled, read, keyOf, savedKey })
  useEffect(() => { latest.current = { enabled, read, keyOf, savedKey } })

  /** The server does not have what is on the screen: neither as the prescription nor as a draft. */
  const hasUnkept = useCallback(() => {
    const now = latest.current
    if (!now.enabled) return false
    const key = now.keyOf(now.read())
    return key === now.savedKey() ? stored.current !== null : key !== stored.current
  }, [])

  const keep = useCallback((): Promise<boolean> => {
    clearTimeout(timer.current)
    if (saving.current) return saving.current.done.then(() => keep())
    if (running.current) return running.current.then(() => (hasUnkept() ? keep() : true))
    if (!hasUnkept()) return Promise.resolve(true)
    const form = latest.current.read()
    const key = latest.current.keyOf(form)
    const nothingLeft = key === latest.current.savedKey()
    const send = async () => {
      try {
        if (nothingLeft) await prescriptionService.discardDraft(visitId)
        else await prescriptionService.keepDraft(visitId, form)
        stored.current = nothingLeft ? null : key
        setKeptAt(nothingLeft ? null : new Date())
        setError(null)
        return true
      } catch (reason) {
        // An old draft left behind is shown again next time, so it need not hold the doctor here.
        if (nothingLeft) return true
        setError(serverMessage(reason, 'What you typed could not be kept.'))
        return false
      }
    }
    running.current = send().finally(() => { running.current = null })
    return running.current
  }, [hasUnkept, visitId])

  /** Call after every change; waits for a pause in typing. */
  const changed = useCallback(() => {
    clearTimeout(timer.current)
    if (saving.current) return
    timer.current = setTimeout(() => { if (hasUnkept()) void keep() }, KEEP_AFTER_MS)
  }, [hasUnkept, keep])
  useEffect(() => () => clearTimeout(timer.current), [])

  /** Around the real save: a late draft must never reappear after the prescription was saved. */
  const pause = useCallback(async () => {
    let finish = () => {}
    const done = new Promise<void>(resolve => { finish = resolve })
    saving.current = { done, finish }
    clearTimeout(timer.current)
    await running.current
  }, [])
  const resume = useCallback((prescriptionSaved: boolean) => {
    if (prescriptionSaved) { stored.current = null; setKeptAt(null); setError(null) }
    saving.current?.finish()
    saving.current = null
    changed()                                      // something may have been typed meanwhile
  }, [changed])

  const loaded = useCallback((key: string) => { stored.current = key }, [])
  return { draft, error, keptAt, hasUnkept, keep, changed, pause, resume, loaded }
}
