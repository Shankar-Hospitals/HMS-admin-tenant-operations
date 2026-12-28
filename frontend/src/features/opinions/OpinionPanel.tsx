/** A-64: in the consultation. Ask another doctor for an opinion, follow it, and read the answer. */
import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useWebSocket } from '@/hooks/useWebSocket'
import { departmentService, doctorService } from '@/services/clinicalService'
import { opinionService, type Opinion } from '@/services/opinionService'
import { askedName, errorText, inputCls, statusText, useRefreshOpinions } from './opinionHelpers'
import { ReasonAction, UrgentBadge } from './shared'

const ACCEPT = 'application/pdf,image/jpeg,image/png'

function Answer({ opinion }: { opinion: Opinion }) {
  return (
    <div className="space-y-1 rounded-lg bg-emerald-50 p-3 text-sm text-gray-900">
      <p className="whitespace-pre-wrap"><span className="font-semibold">Findings:</span> {opinion.findings}</p>
      {opinion.advice && <p className="whitespace-pre-wrap"><span className="font-semibold">Advice:</span> {opinion.advice}</p>}
      {opinion.suggested_medicines && (
        <p className="whitespace-pre-wrap"><span className="font-semibold">Suggested medicines (not prescribed yet):</span> {opinion.suggested_medicines}</p>
      )}
      {opinion.advise_visit && <p className="font-semibold">Advises the patient to book a visit with them, at reception.</p>}
      <p className="text-xs text-gray-600">
        Signed by Dr. {opinion.signed_name}{opinion.signed_registration ? `, ${opinion.signed_registration}` : ''}
        {opinion.signed_at ? ` · ${new Date(opinion.signed_at).toLocaleString('en-IN')}` : ''}
      </p>
    </div>
  )
}

export default function OpinionPanel({ visitId, doctorId, canAsk, saveNotes }: {
  visitId: string
  doctorId?: string | null
  /** Only while the patient is in consultation. */
  canAsk: boolean
  /** Saves the typed notes first, because the specialist reads the saved ones. False stops the request. */
  saveNotes: () => Promise<boolean>
}) {
  const refresh = useRefreshOpinions()
  const [open, setOpen] = useState(false)
  const [target, setTarget] = useState('')   // "doctor:<id>" or "department:<id>"
  const [question, setQuestion] = useState('')
  const [urgent, setUrgent] = useState(false)
  const [files, setFiles] = useState<File[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const { data: opinions = [], isError } = useQuery({ queryKey: ['opinions', 'visit', visitId], queryFn: () => opinionService.forVisit(visitId) })
  const { data: doctors = [] } = useQuery({ queryKey: ['doctors', 'all'], queryFn: () => doctorService.list(), staleTime: 60_000, enabled: open })
  const { data: departments = [] } = useQuery({ queryKey: ['departments'], queryFn: () => departmentService.list(), staleTime: 60_000, enabled: open })
  useWebSocket('visit:update', refresh)

  const attachAll = async (id: string, chosen: File[]) => {
    const failed: string[] = []
    for (const file of chosen) {
      try {
        await opinionService.attach(id, file.name.slice(0, 120), file)
      } catch (error) {
        failed.push(`${file.name}: ${errorText(error, 'not uploaded')}`)
      }
    }
    setNotice(failed.length ? `The request was sent, but some files were not attached. ${failed.join('. ')}` : null)
  }
  const ask = useMutation({
    mutationFn: async () => {
      if (!(await saveNotes())) throw new Error('notes')
      const [kind, id] = target.split(':')
      const opinion = await opinionService.request({
        visit_id: visitId, question: question.trim(), urgency: urgent ? 'urgent' : 'routine',
        ...(kind === 'doctor' ? { to_doctor_id: id } : { to_department_id: id }),
      })
      await attachAll(opinion.id, files)
    },
    onSuccess: () => { setOpen(false); setTarget(''); setQuestion(''); setUrgent(false); setFiles([]) },
    onSettled: refresh,
  })
  const attach = useMutation({ mutationFn: ({ id, chosen }: { id: string; chosen: File[] }) => attachAll(id, chosen), onSettled: refresh })
  const cancel = useMutation({ mutationFn: ({ id, reason }: { id: string; reason: string }) => opinionService.cancel(id, reason), onSettled: refresh })
  const read = useMutation({ mutationFn: (id: string) => opinionService.markRead(id), onSettled: refresh })
  const openFile = useMutation({ mutationFn: ({ id, fileId }: { id: string; fileId: string }) => opinionService.openFile(id, fileId) })
  const actionError = cancel.error ?? read.error ?? openFile.error

  if (!canAsk && opinions.length === 0 && !isError) return null
  return (
    <section aria-label="Specialist opinion" className="space-y-3 rounded-xl border border-gray-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-gray-700">Specialist opinion</h2>
          <p className="text-xs text-gray-500">You keep the patient. The answer comes back here before you finish the consultation.</p>
        </div>
        {canAsk && !open && (
          <button type="button" onClick={() => setOpen(true)} className="rounded-lg border border-primary px-3 py-1.5 text-sm font-medium text-primary">Ask for an opinion</button>
        )}
      </div>
      {isError && <p role="alert" className="text-sm text-red-700">Opinions could not be loaded.</p>}

      {open && (
        <div className="space-y-2 rounded-lg border border-gray-200 p-3">
          <select aria-label="Ask whom" value={target} onChange={e => setTarget(e.target.value)} className={inputCls}>
            <option value="">Choose a doctor or department</option>
            <optgroup label="Doctors">
              {doctors.filter(d => d.is_active && d.id !== doctorId).map(d => (
                <option key={d.id} value={`doctor:${d.id}`}>Dr. {d.full_name} · {d.specialization}</option>
              ))}
            </optgroup>
            <optgroup label="Any doctor in">
              {departments.map(d => <option key={d.id} value={`department:${d.id}`}>{d.name}</option>)}
            </optgroup>
          </select>
          <textarea aria-label="Your question" placeholder="What do you want to know?" value={question} maxLength={2000} rows={3}
            onChange={e => setQuestion(e.target.value)} className={`w-full ${inputCls}`} />
          <label className="flex flex-wrap items-center gap-2 text-sm text-gray-700">
            ECG, X-ray or outside report (PDF or photo, up to 10 MB each)
            <input type="file" multiple accept={ACCEPT} aria-label="Attach files"
              onChange={e => setFiles(Array.from(e.target.files ?? []).slice(0, 10))} className="text-xs" />
          </label>
          <p className="text-xs text-gray-500">They can already see your saved notes, vitals, medicines and verified lab results.</p>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={urgent} onChange={e => setUrgent(e.target.checked)} /> Urgent</label>
          <div className="flex items-center gap-2">
            <button type="button" disabled={!target || question.trim().length < 3 || ask.isPending} onClick={() => ask.mutate()}
              className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">{ask.isPending ? 'Sending…' : 'Send request'}</button>
            <button type="button" onClick={() => setOpen(false)} className="text-xs underline">Close</button>
          </div>
          {ask.isError && (
            <p role="alert" className="text-sm text-red-700">
              {errorText(ask.error, (ask.error as Error).message === 'notes' ? 'Your notes could not be saved, so the request was not sent.' : 'The request was not sent. Try again.')}
            </p>
          )}
        </div>
      )}
      {notice && <p role="alert" className="text-sm text-amber-800">{notice}</p>}
      {actionError && <p role="alert" className="text-sm text-red-700">{errorText(actionError, 'That did not work. Try again.')}</p>}

      {canAsk && opinions.some(o => o.status === 'REQUESTED' || o.status === 'SEE_PATIENT') && (
        <p className="text-xs text-gray-600">To free the room while you wait, use "Send for test" below. The patient shows as back when the opinion is ready.</p>
      )}

      {opinions.length > 0 && (
        <ul className="divide-y divide-gray-100">
          {opinions.map(o => {
            const waiting = o.status === 'REQUESTED' || o.status === 'SEE_PATIENT'
            return (
              <li key={o.id} className="space-y-2 py-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-gray-900">{askedName(o)}</span>
                  <UrgentBadge urgency={o.urgency} />
                  <span className={o.status === 'ANSWERED' && !o.read_at ? 'font-semibold text-emerald-800' : 'text-gray-600'}>{statusText(o)}</span>
                </div>
                <p className="whitespace-pre-wrap text-gray-700">{o.question}</p>
                {o.visit_declined_reason && <p className="text-gray-600">The patient did not want to be seen by the specialist: {o.visit_declined_reason}</p>}
                {o.close_reason && <p className="text-gray-600">Reason: {o.close_reason}</p>}
                {o.status === 'CANCELLED' && o.billing_status === 'BILLED' && <p className="text-amber-800">The fee is already on the bill. Ask reception to refund it.</p>}
                {o.files.length > 0 && (
                  <p className="flex flex-wrap gap-3">
                    {o.files.map(f => (
                      <button key={f.id} type="button" className="text-xs text-primary underline" onClick={() => openFile.mutate({ id: o.id, fileId: f.id })}>{f.label}</button>
                    ))}
                  </p>
                )}
                {o.status === 'ANSWERED' && <Answer opinion={o} />}
                {o.status === 'ANSWERED' && !o.read_at && (
                  <button type="button" disabled={read.isPending} onClick={() => read.mutate(o.id)}
                    className="rounded bg-primary px-3 py-1 text-xs text-white disabled:opacity-50">Mark as read</button>
                )}
                {waiting && (
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="cursor-pointer text-xs text-primary underline">
                      {attach.isPending ? 'Attaching…' : 'Attach a file'}
                      <input type="file" accept={ACCEPT} disabled={attach.isPending} className="sr-only"
                        onChange={e => { const chosen = Array.from(e.target.files ?? []); e.target.value = ''; if (chosen.length) attach.mutate({ id: o.id, chosen }) }} />
                    </label>
                    <ReasonAction label="Cancel request" confirm="Confirm cancel" pending={cancel.isPending} onSubmit={reason => cancel.mutate({ id: o.id, reason })} />
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
