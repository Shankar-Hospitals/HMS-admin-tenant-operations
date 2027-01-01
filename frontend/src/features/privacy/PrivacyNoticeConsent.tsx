/**
 * A-48: the hospital's privacy notice with the patient's answer for each purpose. Controlled: the parent keeps
 * the answers and sends them with the registration or to the consent API.
 */
import { CONSENT_PURPOSES, type PrivacyNotice } from '@/services/consentService'
import type { ConsentDraft } from './consentDraft'

export default function PrivacyNoticeConsent({ notice, value, onChange, self = false }: {
  notice: PrivacyNotice
  value: ConsentDraft
  onChange: (value: ConsentDraft) => void
  /** The patient reads and answers it on their own screen. */
  self?: boolean
}) {
  return (
    <section aria-label="Privacy notice and consent" className="border border-gray-200 rounded-lg p-4 space-y-3 text-sm">
      <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide">Privacy notice (version {notice.version})</p>
      <div tabIndex={0} role="region" aria-label="Text of the privacy notice" className="max-h-40 overflow-y-auto bg-gray-50 rounded p-3 space-y-2 text-gray-700 whitespace-pre-wrap">
        <p>{notice.text_en}</p>
        {notice.text_local && <p lang={notice.local_language ?? undefined}>{notice.text_local}</p>}
      </div>
      <label className="flex items-start gap-2">
        <input type="checkbox" checked={value.shown} onChange={e => onChange({ ...value, shown: e.target.checked })} />
        <span>{self ? 'I have read this notice' : 'The notice was shown or read out to the patient'}</span>
      </label>
      <fieldset className="space-y-1">
        <legend className="text-xs font-medium text-gray-700 mb-1">{self ? 'I agree to:' : 'Patient agrees to:'}</legend>
        {CONSENT_PURPOSES.map(({ key, label }) => (
          <label key={key} className="flex items-start gap-2">
            <input type="checkbox" checked={value.purposes[key]}
              onChange={e => onChange({ ...value, purposes: { ...value.purposes, [key]: e.target.checked } })} />
            <span>{label}</span>
          </label>
        ))}
      </fieldset>
    </section>
  )
}
