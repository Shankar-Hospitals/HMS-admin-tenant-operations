/** A-61: a patient sent for an ECG, lab test or other test mid-consultation. */
import { useState } from 'react'
import type { Visit } from '@/types/common'
import { PatientIdentityLine } from '@/components/shared/PatientHeader'

function minutesSince(iso: string) {
  return Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60_000))
}

/** Doctor's left column: who is away, for what, and who is back. Patients who are back come first. */
export function WaitingForTestList({ visits, selectedId, onOpen, onCallBackIn }: {
  visits: Visit[]
  selectedId?: string
  onOpen: (visit: Visit) => void
  onCallBackIn: (visit: Visit) => void
}) {
  const waiting = visits
    .flatMap(visit => visit.test_wait ? [{ visit, wait: visit.test_wait }] : [])
    .sort((a, b) => Number(b.wait.back) - Number(a.wait.back))
  if (waiting.length === 0) return null
  return (
    <section aria-label="Waiting for test" className="bg-white rounded-xl border border-violet-200 overflow-hidden">
      <div className="px-4 py-2.5 bg-violet-50 border-b border-violet-200 flex items-center">
        <h2 className="text-xs font-semibold text-violet-800">Waiting for test or opinion</h2>
        <span className="ml-auto text-xs bg-violet-100 text-violet-800 px-1.5 py-0.5 rounded-full font-medium">{waiting.length}</span>
      </div>
      <ul className="divide-y divide-violet-100">
        {waiting.map(({ visit, wait }) => (
          <li key={visit.id} className={`px-4 py-3 text-sm space-y-1 ${selectedId === visit.id ? 'bg-violet-50' : ''}`}>
            <div className="flex items-center gap-2 flex-wrap">
              {visit.token_no && (
                <span className="text-xs font-bold text-gray-500 bg-gray-100 px-1.5 py-0.5 rounded">#{visit.token_no}</span>
              )}
              <button type="button" onClick={() => onOpen(visit)} title="Open the notes"
                className="font-medium text-gray-900 hover:underline">{visit.patient_name}</button>
              {wait.back && (
                <span className="text-xs bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded-full font-semibold">Back</span>
              )}
            </div>
            <PatientIdentityLine patient={visit} />
            {wait.note && <p className="text-xs text-gray-600">{wait.note}</p>}
            {wait.tests.map((test, i) => (
              <p key={i} className="text-xs text-gray-600">{test.name}: {test.done ? 'finished' : 'pending'}</p>
            ))}
            <p className="text-xs text-gray-500">Sent {minutesSince(wait.sent_at)} min ago</p>
            <button type="button" onClick={() => onCallBackIn(visit)}
              className={`w-full px-3 py-1.5 rounded-lg text-xs font-medium ${wait.back
                ? 'bg-primary text-white hover:bg-primary/90'
                : 'border border-gray-300 text-gray-700 hover:bg-gray-50'}`}>
              Call back in
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Under the consultation form: saves the notes and moves the patient to the list above. */
export function SendForTest({ disabled, sending, onSend }: {
  disabled: boolean
  sending: boolean
  onSend: (note: string) => void
}) {
  const [note, setNote] = useState('')
  return (
    <div className="flex flex-wrap items-center gap-3 pt-2">
      <button type="button" disabled={disabled || sending} onClick={() => onSend(note.trim())}
        className="border border-violet-600 text-violet-800 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-violet-50 disabled:opacity-60">
        {sending ? 'Sending…' : 'Send for test'}
      </button>
      <input aria-label="Test name or remark" value={note} maxLength={200} onChange={e => setNote(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') e.preventDefault() }}
        placeholder="Test, if not ordered here (optional)"
        className="border border-gray-300 rounded-lg px-3 py-2 text-sm w-72" />
      <p className="w-full text-xs text-gray-500">Saves the notes and frees the room for the next patient. The visit stays open.</p>
    </div>
  )
}
