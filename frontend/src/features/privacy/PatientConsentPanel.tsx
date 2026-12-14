/**
 * A-48: a patient's consent on their record and at check-in. Asks for consent when the hospital's current
 * notice has not been answered yet (new patient or a new notice version) and lets reception withdraw a consent.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CONSENT_PURPOSES, consentService, type ConsentPurpose } from '@/services/consentService'
import PrivacyNoticeConsent from './PrivacyNoticeConsent'
import { EMPTY_CONSENT, type ConsentDraft } from './consentDraft'

export default function PatientConsentPanel({ patientId, canEdit = true }: { patientId: string; canEdit?: boolean }) {
  const qc = useQueryClient()
  const [draft, setDraft] = useState<ConsentDraft>(EMPTY_CONSENT)
  const [withdrawing, setWithdrawing] = useState<ConsentPurpose | null>(null)
  const [reason, setReason] = useState('')
  const { data: status } = useQuery({ queryKey: ['consents', patientId], queryFn: () => consentService.status(patientId) })
  const { data: notice } = useQuery({ queryKey: ['privacy-notice'], queryFn: consentService.currentNotice, staleTime: 300_000 })
  const done = () => qc.invalidateQueries({ queryKey: ['consents', patientId] })

  const capture = useMutation({
    mutationFn: () => consentService.capture(patientId, { notice_version: notice!.version, purposes: draft.purposes }),
    onSuccess: () => { setDraft(EMPTY_CONSENT); done() },
  })
  const withdraw = useMutation({
    mutationFn: (purpose: ConsentPurpose) => consentService.withdraw(patientId, purpose, reason.trim() || undefined),
    onSuccess: () => { setWithdrawing(null); setReason(''); done() },
  })

  if (!status) return null
  return (
    <div className="space-y-3 text-sm">
      {status.needs_consent && notice && (
        <div role="alert" className="bg-amber-50 border border-amber-200 rounded-lg p-3 space-y-2">
          <p className="font-medium text-amber-800">
            {Object.values(status.purposes).some(Boolean)
              ? 'The privacy notice has changed. Ask the patient again.'
              : 'Consent to the privacy notice has not been recorded.'}
          </p>
          {canEdit && (
            <>
              <PrivacyNoticeConsent notice={notice} value={draft} onChange={setDraft} />
              {capture.isError && <p className="text-xs text-red-600">Could not save the consent. Try again.</p>}
              <button type="button" disabled={!draft.shown || capture.isPending} onClick={() => capture.mutate()}
                className="bg-primary text-white px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-50">
                Save consent
              </button>
            </>
          )}
        </div>
      )}
      <ul aria-label="Consent" className="space-y-1">
        {CONSENT_PURPOSES.map(({ key, label }) => {
          const row = status.purposes[key]
          const state = !row ? 'Not asked' : row.active ? 'Given' : row.withdrawn_at ? 'Withdrawn' : 'Declined'
          return (
            <li key={key} className="flex items-center justify-between gap-2">
              <span className="text-gray-700">{label}</span>
              <span className="flex items-center gap-2 shrink-0">
                <span className={`text-xs px-2 py-0.5 rounded-full ${row?.active ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-600'}`}>{state}</span>
                {canEdit && row?.active && withdrawing !== key && (
                  <button type="button" onClick={() => { setWithdrawing(key); setReason('') }}
                    className="text-xs text-red-600 hover:underline">Withdraw</button>
                )}
              </span>
            </li>
          )
        })}
      </ul>
      {withdrawing && (
        <div className="border border-red-200 bg-red-50 rounded-lg p-3 space-y-2">
          <label className="block text-xs font-medium text-gray-700" htmlFor="withdraw-reason">Reason (optional)</label>
          <input id="withdraw-reason" value={reason} onChange={e => setReason(e.target.value)} maxLength={500}
            className="w-full border border-gray-300 rounded px-2 py-1 text-sm" />
          {withdraw.isError && <p className="text-xs text-red-600">Could not withdraw the consent. Try again.</p>}
          <div className="flex gap-2">
            <button type="button" onClick={() => setWithdrawing(null)} className="text-xs text-gray-600">Cancel</button>
            <button type="button" disabled={withdraw.isPending} onClick={() => withdraw.mutate(withdrawing)}
              className="bg-red-600 text-white px-3 py-1 rounded text-xs font-medium disabled:opacity-50">
              Confirm withdrawal
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
