import { useHasRole } from '@/lib/roles'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { identityText, type PatientLabel } from '@/lib/patientLabel'
import { consentService } from '@/services/consentService'
import ClinicalAlertBanner from './ClinicalAlertBanner'
import PriorityBadge from './PriorityBadge'

/** UHID, age and sex under a name on a worklist card (HMS-R034). Never use it on a screen the public can see. */
export function PatientIdentityLine({ patient, className = '' }: { patient: PatientLabel; className?: string }) {
  const text = identityText(patient)
  return text ? <span className={`block text-xs font-medium text-gray-600 ${className}`}>{text}</span> : null
}

/** The server gives these to the same roles; the others are not asked, so nothing fails for them. */
const SEES_CONSENT = ['receptionist', 'nurse', 'doctor', 'hospital_admin']
const SEES_ALLERGIES = ['receptionist', 'nurse', 'doctor', 'pharmacist', 'hospital_admin']

function ConsentNote({ patientId }: { patientId: string }) {
  const { data } = useQuery({ queryKey: ['consents', patientId], queryFn: () => consentService.status(patientId), staleTime: 60_000 })
  if (!data) return null
  const treatment = data.purposes?.treatment
  // Nothing published to consent to, and nothing recorded: say nothing, never "given".
  if (!treatment && !data.needs_consent) return null
  const [text, style] = treatment && !treatment.active
    ? [treatment.withdrawn_at ? 'Consent to treatment withdrawn' : 'Consent to treatment declined', 'bg-red-100 text-red-800']
    : !treatment ? ['Consent not recorded', 'bg-amber-100 text-amber-900']
    : data.needs_consent ? ['Privacy notice changed: ask consent again', 'bg-amber-100 text-amber-900']
    : ['Consent given', 'bg-green-100 text-green-800']
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${style}`}>{text}</span>
}

/**
 * Who the patient is, at the top of every page where someone works on them (HMS-R034): name, UHID, age, sex, token and
 * priority, with consent and allergies for the roles that may see them.
 */
export default function PatientHeader({ patient, title, as: Heading = 'h1', titleId, editAllergies = false, children }: {
  patient: PatientLabel
  /** What is being done, put before the name: "Consultation". */
  title?: string
  as?: 'h1' | 'h2'
  titleId?: string
  editAllergies?: boolean
  children?: ReactNode
}) {
  const seesConsent = useHasRole(...SEES_CONSENT)
  const seesAllergies = useHasRole(...SEES_ALLERGIES)
  const id = patient.patient_id
  return (
    <section aria-label="Patient" className="w-full space-y-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {patient.token_no != null && <span className="rounded bg-gray-100 px-2 py-0.5 text-sm font-bold text-gray-700">#{patient.token_no}</span>}
        <Heading id={titleId} className="min-w-0 break-words text-xl font-semibold text-gray-900">
          {title ? `${title} — ` : ''}{patient.patient_name || 'Patient'}
        </Heading>
        <span className="text-sm font-medium text-gray-700">{identityText(patient)}</span>
        <PriorityBadge priority={patient.priority ?? undefined} />
        {id && seesConsent && <ConsentNote patientId={id} />}
      </div>
      {id && seesAllergies && <ClinicalAlertBanner patientId={id} canEdit={editAllergies} />}
      {children}
    </section>
  )
}
