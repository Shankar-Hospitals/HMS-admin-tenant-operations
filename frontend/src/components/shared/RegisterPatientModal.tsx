import { useEffect, useRef, useState } from 'react'
import { useQueryClient, useMutation, useQuery } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { zodFormResolver } from '@/lib/zodFormResolver'
import { z } from 'zod'
import { patientService, type PatientCreate, type PatientDuplicateCandidate } from '@/services/patientService'
import type { Patient } from '@/types/common'
import { consentService } from '@/services/consentService'
import PrivacyNoticeConsent from '@/features/privacy/PrivacyNoticeConsent'
import { EMPTY_CONSENT, type ConsentDraft } from '@/features/privacy/consentDraft'
import { translationService } from '@/services/translationService'
import { localDay } from '@/lib/localDay'
import FormField from '@/components/shared/FormField'
import { PatientIdentityLine } from '@/components/shared/PatientHeader'
import { fullName } from '@/lib/patientLabel'

const LABEL = 'block text-xs font-medium text-gray-700 mb-1'

// ── Helpers ───────────────────────────────────────────────────────────────────

function formatAadhar(raw: string): string {
  const digits = raw.replace(/\D/g, '').slice(0, 12)
  return digits.replace(/(\d{4})(?=\d)/g, '$1-')
}

function calcAge(dob: string): number | null {
  if (!dob) return null
  const birth = new Date(dob)
  if (isNaN(birth.getTime())) return null
  const today = new Date()
  let age = today.getFullYear() - birth.getFullYear()
  const m = today.getMonth() - birth.getMonth()
  if (m < 0 || (m === 0 && today.getDate() < birth.getDate())) age--
  return age < 0 ? 0 : age
}

const patientSchema = z.object({
  first_name: z.string().min(1, 'Required'),
  last_name: z.string().optional(),   // HMS-R036: many patients use one name
  phone: z.string().min(10, 'Enter valid phone').max(15, 'Enter valid phone'),
  gender: z.enum(['male', 'female', 'other'], { error: 'Select gender' }),
  dob: z.string().optional().refine(
    v => !v || new Date(v) <= new Date(),
    'Date of birth cannot be a future date'
  ),
  // HMS-R036: typed when the patient does not know the birth date; the server works out an estimated one
  age: z.string().optional(),
  age_unit: z.enum(['years', 'months']),
  email: z.string().email('Invalid email').optional().or(z.literal('')),
  blood_group: z.string().optional(),
  address: z.string().optional(),
  insurance_provider: z.string().optional(),
  insurance_id: z.string().optional(),
  // A-21: optional; when given it must be 12 digits. Stored encrypted by the server.
  aadhar_number: z.string()
    .transform(v => v.replace(/-/g, ''))
    .pipe(z.string().regex(/^(\d{12})?$/, 'Aadhaar must be exactly 12 digits'))
    .optional(),
  legacy_uhid: z.string().max(30, 'Max 30 characters').optional(),
  emergency_contact_name: z.string().optional(),
  emergency_contact_phone: z.string().optional(),
  emergency_contact_relation: z.string().optional(),
  preferred_language: z.string().optional(),   // A-51
}).superRefine((v, ctx) => {
  if (v.dob || !v.age?.trim()) return
  const limit = v.age_unit === 'months' ? 35 : 130
  if (!/^\d+$/.test(v.age.trim()) || Number(v.age) > limit) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, path: ['age'], message: `Enter a whole number up to ${limit}` })
  }
})

type FormValues = z.infer<typeof patientSchema>

function inputCls(hasError: boolean) {
  return `w-full border ${hasError ? 'border-red-400' : 'border-gray-300'} rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 ${hasError ? 'focus:ring-red-200' : 'focus:ring-primary/30'} focus:border-primary`
}

// ── Component ─────────────────────────────────────────────────────────────────

export function RegisterPatientModal({
  onClose,
  onSuccess,
  prefillPhone,
  prefillName,
}: {
  onClose: () => void
  /** Called with the new patient, or with the registered patient the staff chose instead */
  onSuccess: (patient: Patient) => void
  /** Optionally pre-fill the phone field (e.g. from appointment search) */
  prefillPhone?: string
  /** What was searched for, when it was a name */
  prefillName?: string
}) {
  const qc = useQueryClient()
  const [duplicates, setDuplicates] = useState<PatientDuplicateCandidate[] | null>(null)
  const [pendingValues, setPendingValues] = useState<PatientCreate | null>(null)
  // A-48: the current privacy notice is shown at registration and the answers are saved with the patient
  const { data: notice, refetch: refetchNotice } = useQuery({
    queryKey: ['privacy-notice'], queryFn: consentService.currentNotice, staleTime: 300_000,
  })
  // A-51: offer the hospital's second language for printed instructions
  const { data: languages } = useQuery({
    queryKey: ['language-settings'], queryFn: translationService.settings, staleTime: 300_000,
  })
  const secondLanguage = languages?.supported.find(l => l.code === languages.second_language)
  const [consentDraft, setConsentDraft] = useState<ConsentDraft>(EMPTY_CONSENT)
  const [consentError, setConsentError] = useState<string | null>(null)

  const { mutate, isPending, error: createError } = useMutation({
    mutationFn: (data: PatientCreate) => patientService.create(data),
    onSuccess: (patient) => {
      qc.invalidateQueries({ queryKey: ['patients'] })
      onSuccess(patient)
    },
    onError: (err) => {
      const detail = (err as { response?: { status?: number; data?: { detail?: { duplicates?: PatientDuplicateCandidate[] } } } })?.response
      if (detail?.status === 409 && detail.data?.detail?.duplicates) {
        setDuplicates(detail.data.detail.duplicates)
      }
      if ((detail?.data?.detail as { code?: string } | undefined)?.code === 'PRIVACY_NOTICE_OUTDATED') {
        setConsentDraft(EMPTY_CONSENT)
        setConsentError('The privacy notice has just changed. Show the new notice and ask the patient again.')
        refetchNotice()
      }
    },
  })

  const {
    register,
    handleSubmit,
    setValue,
    watch,
    formState: { errors, isDirty },
  } = useForm<FormValues>({
    resolver: zodFormResolver(patientSchema),
    defaultValues: { phone: prefillPhone ?? '', first_name: prefillName ?? '', age_unit: 'years' },
  })

  const dobValue = watch('dob')
  const calculatedAge = dobValue ? calcAge(dobValue) : null
  const todayStr = localDay()

  // HMS-R036: a click beside the form, Cancel and the cross ask first when something was typed.
  const [confirmClose, setConfirmClose] = useState(false)
  const typed = isDirty || JSON.stringify(consentDraft) !== JSON.stringify(EMPTY_CONSENT)
  const close = () => (typed ? setConfirmClose(true) : onClose())
  const keepButton = useRef<HTMLButtonElement>(null)
  useEffect(() => { if (confirmClose) keepButton.current?.focus() }, [confirmClose])

  // HMS-R036: the person at the desk is already registered: go on with them, in one click.
  const choose = useMutation({
    mutationFn: (id: string) => patientService.get(id),
    onSuccess,
  })

  const onSubmit = ({ age, age_unit, ...values }: FormValues) => {
    if (notice && !consentDraft.shown) {
      setConsentError('Show the privacy notice to the patient and record their answers.')
      return
    }
    setConsentError(null)
    const data: PatientCreate = {
      ...values,
      last_name: values.last_name ?? '',
      email: values.email || undefined,
      dob: values.dob || undefined,
      aadhar_number: values.aadhar_number || undefined,
      legacy_uhid: values.legacy_uhid?.trim() || undefined,
      preferred_language: values.preferred_language || undefined,
      age: calculatedAge ?? (age?.trim() && age_unit === 'years' ? Number(age) : undefined),
      age_months: !values.dob && age?.trim() && age_unit === 'months' ? Number(age) : undefined,
      consent: notice ? { notice_version: notice.version, purposes: consentDraft.purposes } : undefined,
    }
    setPendingValues(data)
    setDuplicates(null)
    mutate(data)
  }

  const confirmOverride = () => {
    if (!pendingValues) return
    setDuplicates(null)
    mutate({ ...pendingValues, override_duplicate: true })
  }

  return (
    <div
      className="fixed inset-0 !m-0 bg-black/40 z-50 flex items-center justify-center p-4"
      onClick={close}
    >
      <div
        role="dialog" aria-modal="true" aria-labelledby="register-patient-title"
        className="bg-white rounded-2xl shadow-xl w-full max-w-2xl overflow-y-auto max-h-[90vh]"
        onClick={e => e.stopPropagation()}
      >
        <div className="p-6 border-b border-gray-100 flex items-center justify-between">
          <h2 id="register-patient-title" className="font-semibold text-gray-900">Register New Patient</h2>
          <button aria-label="Close" onClick={close} className="text-gray-400 hover:text-gray-700">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {confirmClose && (
          <div role="alertdialog" aria-label="Close without registering?" className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 border-b border-amber-200 bg-amber-50 px-6 py-3 text-sm text-amber-900">
            <p>The patient is not registered yet. Close and lose what you typed?</p>
            <div className="flex gap-2">
              <button ref={keepButton} type="button" onClick={() => setConfirmClose(false)}
                className="rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-white hover:bg-primary/90">Keep typing</button>
              <button type="button" onClick={onClose}
                className="rounded-lg border border-amber-700 px-3 py-1.5 text-xs font-medium hover:bg-amber-100">Close and lose it</button>
            </div>
          </div>
        )}

        <form onSubmit={handleSubmit(onSubmit)} className="p-6 space-y-4">
          {createError && !duplicates && !consentError && (
            <div className="bg-red-50 border border-red-200 rounded-lg px-4 py-3 text-sm text-red-700">
              Registration failed. Please try again.
            </div>
          )}

          {duplicates && duplicates.length > 0 && (
            <div className="bg-amber-50 border border-amber-200 rounded-lg px-4 py-3 space-y-3">
              <p className="text-sm font-medium text-amber-800">
                Possible duplicate patient{duplicates.length > 1 ? 's' : ''} found
              </p>
              <ul className="space-y-1.5">
                {duplicates.map(d => (
                  <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 text-xs text-amber-900 bg-white rounded-lg border border-amber-200 px-3 py-2">
                    <div>
                      <span className="font-medium">{fullName(d)}</span>
                      <PatientIdentityLine patient={d} />
                      <span className="block text-gray-600 mt-0.5">
                        Same {d.matched_on.map(m => m === 'aadhar_number' ? 'Aadhaar' : m).join(' and ')} · {d.phone}
                      </span>
                    </div>
                    <button type="button" disabled={isPending || choose.isPending} onClick={() => choose.mutate(d.id)}
                      aria-label={`Use this patient: ${fullName(d)}, ${d.uhid}`}
                      className="rounded-lg bg-primary px-3 py-2 text-xs font-medium text-white hover:bg-primary/90 disabled:opacity-60">
                      Use this patient
                    </button>
                  </li>
                ))}
              </ul>
              {choose.isError && <p role="alert" className="text-xs text-red-700">The patient could not be opened. Try again.</p>}
              <div className="flex gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setDuplicates(null)}
                  className="flex-1 border border-amber-300 text-amber-700 py-2 rounded-lg text-xs font-medium hover:bg-amber-100"
                >
                  Back to the form
                </button>
                <button
                  type="button"
                  disabled={isPending}
                  onClick={confirmOverride}
                  className="flex-1 bg-amber-600 text-white py-2 rounded-lg text-xs font-medium hover:bg-amber-700 disabled:opacity-60"
                >
                  {isPending ? 'Registering…' : 'Someone else: register anyway'}
                </button>
              </div>
            </div>
          )}

          <div className="grid grid-cols-2 gap-4">
            <FormField labelClassName={LABEL} label="First Name *" error={errors.first_name?.message}>
              <input {...register('first_name')} autoFocus className={inputCls(!!errors.first_name)} placeholder="First name" />
            </FormField>
            <FormField labelClassName={LABEL} label="Last Name" error={errors.last_name?.message}>
              <input {...register('last_name')} className={inputCls(!!errors.last_name)} placeholder="Last name, if any" />
            </FormField>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <FormField labelClassName={LABEL} label="Phone *" error={errors.phone?.message}>
              <input {...register('phone')} type="tel" className={inputCls(!!errors.phone)} placeholder="10-digit mobile" />
            </FormField>
            <FormField labelClassName={LABEL} label="Gender *" error={errors.gender?.message}>
              <select {...register('gender')} className={inputCls(!!errors.gender)}>
                <option value="">Select gender</option>
                <option value="male">Male</option>
                <option value="female">Female</option>
                <option value="other">Other</option>
              </select>
            </FormField>
          </div>

          <div className="grid grid-cols-3 gap-4">
            <FormField labelClassName={LABEL} label="Date of Birth" error={errors.dob?.message}>
              <input
                {...register('dob')}
                type="date"
                max={todayStr}
                className={inputCls(!!errors.dob)}
              />
            </FormField>
            {calculatedAge !== null ? (
              <FormField labelClassName={LABEL} label="Age">
                <input type="text" readOnly value={`${calculatedAge} yrs`} className={inputCls(false) + ' bg-gray-50 cursor-default text-gray-500'} />
              </FormField>
            ) : (
              <div className="flex gap-2 items-start">
                <div className="flex-1 min-w-0">
                  <FormField labelClassName={LABEL} label="or Age" error={errors.age?.message}>
                    <input {...register('age')} inputMode="numeric" className={inputCls(!!errors.age)} placeholder="e.g. 34" />
                  </FormField>
                </div>
                <select {...register('age_unit')} aria-label="Age in" className={inputCls(false) + ' mt-5 !w-24 !px-2'}>
                  <option value="years">years</option>
                  <option value="months">months</option>
                </select>
              </div>
            )}
            {secondLanguage && (
              <FormField labelClassName={LABEL} label="Prescription language">
                <select aria-label="Prescription language" {...register('preferred_language')} className={inputCls(false)}>
                  <option value="">English</option>
                  <option value={secondLanguage.code}>English + {secondLanguage.native_name} ({secondLanguage.name})</option>
                </select>
              </FormField>
            )}
            <FormField labelClassName={LABEL} label="Blood Group" error={errors.blood_group?.message}>
              <select {...register('blood_group')} className={inputCls(false)}>
                <option value="">Unknown</option>
                {['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'].map(bg => (
                  <option key={bg} value={bg}>{bg}</option>
                ))}
              </select>
            </FormField>
          </div>

          <FormField labelClassName={LABEL} label="Aadhaar Number (optional)" error={errors.aadhar_number?.message}>
            <input
              {...register('aadhar_number')}
              className={inputCls(!!errors.aadhar_number)}
              placeholder="XXXX-XXXX-XXXX"
              maxLength={14}
              inputMode="numeric"
              onChange={e => {
                const formatted = formatAadhar(e.target.value)
                e.target.value = formatted
                setValue('aadhar_number', formatted, { shouldValidate: true })
              }}
            />
          </FormField>

          <FormField labelClassName={LABEL} label="Previous UHID (optional)" error={errors.legacy_uhid?.message}>
            <input {...register('legacy_uhid')} className={inputCls(!!errors.legacy_uhid)} maxLength={30}
              placeholder="Number from the old system" />
          </FormField>

          <FormField labelClassName={LABEL} label="Email" error={errors.email?.message}>
            <input {...register('email')} type="email" className={inputCls(!!errors.email)} placeholder="patient@email.com" />
          </FormField>

          <FormField labelClassName={LABEL} label="Address" error={errors.address?.message}>
            <textarea {...register('address')} rows={2} className={inputCls(false) + ' resize-none'} placeholder="Full address" />
          </FormField>

          <div className="grid grid-cols-2 gap-4">
            <FormField labelClassName={LABEL} label="Insurance Provider" error={errors.insurance_provider?.message}>
              <input {...register('insurance_provider')} className={inputCls(false)} placeholder="e.g. Star Health" />
            </FormField>
            <FormField labelClassName={LABEL} label="Insurance ID" error={errors.insurance_id?.message}>
              <input {...register('insurance_id')} className={inputCls(false)} placeholder="Policy number" />
            </FormField>
          </div>

          <div className="pt-1">
            <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">Emergency Contact</p>
            <div className="grid grid-cols-3 gap-4">
              <FormField labelClassName={LABEL} label="Name" error={errors.emergency_contact_name?.message}>
                <input {...register('emergency_contact_name')} className={inputCls(false)} placeholder="Contact name" />
              </FormField>
              <FormField labelClassName={LABEL} label="Phone" error={errors.emergency_contact_phone?.message}>
                <input {...register('emergency_contact_phone')} type="tel" className={inputCls(false)} placeholder="10-digit mobile" />
              </FormField>
              <FormField labelClassName={LABEL} label="Relation" error={errors.emergency_contact_relation?.message}>
                <input {...register('emergency_contact_relation')} className={inputCls(false)} placeholder="e.g. Spouse" />
              </FormField>
            </div>
          </div>

          {notice && <PrivacyNoticeConsent notice={notice} value={consentDraft} onChange={setConsentDraft} />}
          {consentError && <p role="alert" className="text-sm text-red-700">{consentError}</p>}

          <div className="flex gap-3 pt-2">
            <button
              type="button"
              onClick={close}
              className="flex-1 border border-gray-300 text-gray-700 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isPending}
              className="flex-1 bg-primary text-white py-2.5 rounded-lg text-sm font-medium hover:bg-primary/90 disabled:opacity-60"
            >
              {isPending ? 'Registering…' : 'Register Patient'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
