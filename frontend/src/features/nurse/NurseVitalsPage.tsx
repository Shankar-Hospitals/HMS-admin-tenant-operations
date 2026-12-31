/**
 * Nurse Station
 *
 * Left  – Awaiting Vitals: click a row to open the vitals form
 * Right – nurse procedures, and the patients completed today
 * What happens after the consultation (pharmacy, lab, billing) is on the Patient Routing page.
 */
import { useState, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import VitalFlags from '@/components/shared/VitalFlags'
import { useForm, useWatch } from 'react-hook-form'
import { zodFormResolver } from '@/lib/zodFormResolver'
import { z } from 'zod'
import { visitService, vitalsService, type VitalsCreate } from '@/services/visitService'
import { nurseDeptService } from '@/services/nurseDeptService'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import { formNumber, numberRangeMessage } from '@/lib/formNumber'
import StatusBadge from '@/components/shared/StatusBadge'
import { visitStatus } from '@/lib/visitStatus'
import type { Visit } from '@/types/common'
import { ProcedureNurseQueue } from '@/features/procedures/ProcedurePanels'
import PriorityBadge from '@/components/shared/PriorityBadge'
import ListState from '@/components/shared/ListState'
import { ALL_REQUIRED, ALL_VITALS, isMeasurement, MEASUREMENTS, NOT_TAKEN_REASONS, VITAL_NAMES, type Measurement, type VitalName } from '@/lib/vitalRequirements'
import FormField from '@/components/shared/FormField'
import PatientHeader, { PatientIdentityLine } from '@/components/shared/PatientHeader'
import { SkipVitalsDialog, VitalsSkippedNotice } from '@/components/shared/SkipVitals'
import { useMaySkipVitals } from '@/hooks/useMaySkipVitals'
import PageHeader from '@/components/shared/PageHeader'

const LABEL = 'block text-xs font-medium text-gray-600 mb-1'

// The empty option comes first: Number('') is 0, so the number option would turn a blank pain score into 0.
const vital = (min: number, max: number, whole = false) =>
  z.union([z.literal(''), formNumber(min, max, whole).optional()], { error: numberRangeMessage(min, max, whole) })

const vitalsSchema = z.object({
  bp_systolic: vital(40, 300, true),
  bp_diastolic: vital(20, 200, true),
  temperature: vital(86, 113.9),
  weight: vital(1, 500),
  height: vital(30, 250),
  spo2: vital(1, 100, true),
  pulse: vital(20, 300, true),
  respiratory_rate: vital(4, 80, true),
  pain_score: vital(0, 10, true),
  blood_glucose: vital(10, 800),
  chief_complaint: z.string().optional(),
  allergies: z.string().optional(),
  known_no_allergies: z.boolean().optional(),
  general_condition: z.string().optional(),
  level_of_consciousness: z.string().optional(),
  nurse_notes: z.string().optional(),
})

type VitalsForm = z.infer<typeof vitalsSchema>

// Pass this to reset() when leaving a patient. A bare reset() goes back to the last draft that was loaded,
// which put that patient's values in the next patient's form.
const EMPTY_VITALS: VitalsForm = {
  bp_systolic: '', bp_diastolic: '', temperature: '', weight: '', height: '', spo2: '', pulse: '',
  respiratory_rate: '', pain_score: '', blood_glucose: '', chief_complaint: '', allergies: '',
  known_no_allergies: false, general_condition: '', level_of_consciousness: '', nurse_notes: '',
}

const isBlank = (value: unknown) => value === undefined || value === null || String(value).trim() === ''

function fahrenheitToCelsius(f: number): number {
  return Math.round(((f - 32) * 5 / 9) * 10) / 10
}

function celsiusToFahrenheit(c: number): number {
  return Math.round(((c * 9 / 5) + 32) * 10) / 10
}

function apiErrorMessage(err: unknown, fallback: string): string {
  const response = (err as { response?: { status?: number; data?: { detail?: unknown }; headers?: Record<string, string> } })?.response
  const detail = response?.data?.detail
  const message = typeof detail === 'string'
    ? detail
    : Array.isArray(detail)
      ? detail.map(item => typeof item === 'string' ? item : (item as { msg?: string })?.msg ?? 'Invalid value').join(' ')
      : fallback
  if (response?.status === 500) {
    const requestId = response.headers?.['x-request-id'] ?? response.headers?.['x-correlation-id']
    return `${message}${requestId ? ` Reference: ${requestId}` : ''}`
  }
  if (!response) return 'Unable to reach the HMS server.'
  return `${message} (HTTP ${response.status})`
}

export default function NurseVitalsPage() {
  const [selectedVisit, setSelectedVisit] = useState<Visit | null>(null)
  const [activeDeptId, setActiveDeptId] = useState<string | undefined>(undefined)
  const [completedOpen, setCompletedOpen] = useState(false)
  const qc = useQueryClient()
  // Fetch all departments this nurse is assigned to
  const { data: myDepts = [] } = useQuery<import('@/types/common').NurseDepartment[]>({
    queryKey: ['my-departments'],
    queryFn: () => nurseDeptService.myDepartments(),
    retry: false,
  })

  const deptId = myDepts.length === 1 ? myDepts[0].department_id : activeDeptId

  // Awaiting Vitals = patients waiting for the nurse OR mid pre-vitals draft
  // (canonical states: WAITING_FOR_NURSE, IN_PRE_VITAL).
  // Both statuses in one request (HMS-R005), with those sent to the doctor without vitals, which are still owed (HMS-R045).
  const nurseList = useQuery({
    queryKey: ['visits', 'nurse', deptId],
    queryFn: () => visitService.list({ status: 'WAITING_FOR_NURSE,IN_PRE_VITAL', vitals_owed: true, department_id: deptId }),
    refetchInterval: 30_000,
  })
  // In the order the server sends: today first, by priority, then by token number (HMS-R020).
  const { data: registeredVisits = [], refetch: refetchRegistered } = nurseList

  // Only history: its own interval is enough, live updates do not refresh it.
  const completedList = useQuery({
    queryKey: ['visits', 'nurse-completed', deptId],
    queryFn: () => visitService.list({ status: 'CONSULTATION_COMPLETED,CLOSED', department_id: deptId }),
    refetchInterval: 30_000,
  })
  const todayStr = new Date().toLocaleDateString('en-CA') // YYYY-MM-DD in local time
  const completedVisits = (completedList.data ?? [])
    .filter(v => new Date(v.created_at).toLocaleDateString('en-CA') === todayStr)
    .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())

  const refreshVisits = useRefreshSoon(() => {
    refetchRegistered()
  })
  useWebSocket('visit:update', refreshVisits)
  useWebSocket('queue:update', refreshVisits)

  const { register, handleSubmit, reset, control, setValue, setFocus, watch, formState: { errors } } = useForm<VitalsForm>({
    resolver: zodFormResolver(vitalsSchema),
    defaultValues: EMPTY_VITALS,
  })

  // Reopening a draft must load previously saved values — fetch the latest
  // vitals row (if any) whenever the nurse expands a patient's accordion.
  const { data: existingVitals } = useQuery({
    queryKey: ['vitals', selectedVisit?.id],
    queryFn: () => vitalsService.get(selectedVisit!.id),
    enabled: !!selectedVisit?.id,
    retry: false,
  })
  const maySkip = useMaySkipVitals()
  const [skipping, setSkipping] = useState<Visit | null>(null)
  const isCompletedAlready = existingVitals?.status === 'completed'

  // HMS-R037: the department and the patient's age decide what is asked. Until that is known everything is, as before.
  const { data: levels = ALL_REQUIRED } = useQuery({
    queryKey: ['vital-requirements', selectedVisit?.id],
    queryFn: () => vitalsService.requirementsFor(selectedVisit!.id),
    enabled: !!selectedVisit?.id,
  })
  const asks = (...vitals: VitalName[]) => vitals.some(vital => levels[vital] !== 'hidden')
  const star = (vital: VitalName) => (levels[vital] === 'required' ? ' *' : '')
  const [notTaken, setNotTaken] = useState<Partial<Record<Measurement, string>>>({})

  useEffect(() => {
    if (!selectedVisit) return
    if (existingVitals && existingVitals.status === 'draft') {
      reset({
        bp_systolic: existingVitals.bp_systolic ?? '',
        bp_diastolic: existingVitals.bp_diastolic ?? '',
        temperature: existingVitals.temperature !== undefined && existingVitals.temperature !== null
          ? celsiusToFahrenheit(existingVitals.temperature) : '',
        weight: existingVitals.weight ?? '',
        height: existingVitals.height ?? '',
        spo2: existingVitals.spo2 ?? '',
        pulse: existingVitals.pulse ?? '',
        respiratory_rate: existingVitals.respiratory_rate ?? '',
        pain_score: existingVitals.pain_score ?? '',
        blood_glucose: existingVitals.blood_glucose ?? '',
        chief_complaint: existingVitals.chief_complaint ?? '',
        allergies: existingVitals.allergies ?? '',
        known_no_allergies: existingVitals.known_no_allergies ?? false,
        general_condition: existingVitals.general_condition ?? '',
        level_of_consciousness: existingVitals.level_of_consciousness ?? '',
        nurse_notes: existingVitals.nurse_notes ?? '',
      } as VitalsForm)
      setNotTaken(existingVitals.not_taken ?? {})
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedVisit?.id, existingVitals])

  // Live BMI computation
  const watchWeight = useWatch({ control, name: 'weight' })
  const watchHeight = useWatch({ control, name: 'height' })
  const watchKna = useWatch({ control, name: 'known_no_allergies' })
  const typed = useWatch({ control })
  const liveBmi = (() => {
    const w = Number(watchWeight)
    const h = Number(watchHeight)
    if (!w || !h || h <= 0) return null
    return Math.round((w / Math.pow(h / 100, 2)) * 10) / 10
  })()
  const bmiCategory = (bmi: number) => {
    if (bmi < 18.5) return { label: 'Underweight', cls: 'bg-blue-100 text-blue-700 border-blue-200' }
    if (bmi < 25)   return { label: 'Normal',      cls: 'bg-green-100 text-green-700 border-green-200' }
    if (bmi < 30)   return { label: 'Overweight',  cls: 'bg-yellow-100 text-yellow-700 border-yellow-200' }
    return              { label: 'Obese',          cls: 'bg-red-100 text-red-700 border-red-200' }
  }

  // KNA and a specific allergy text are mutually exclusive.
  useEffect(() => {
    if (watchKna) setValue('allergies', '')
  }, [watchKna, setValue])

  const [activeSubmission, setActiveSubmission] = useState<'draft' | 'completed' | null>(null)
  const [clientValidationError, setClientValidationError] = useState<string | null>(null)
  const [draftSaved, setDraftSaved] = useState(false)

  // Save vitals — status decides whether the visit stays in IN_PRE_VITAL
  // (draft) or transitions to WAITING_FOR_DOCTOR (completed).
  const { mutate: submitVitals, isPending, error: vitalsError, reset: resetVitalsMutation } = useMutation({
    mutationFn: (data: VitalsCreate) => vitalsService.record(data),
    onSuccess: (_, vars) => {
      setActiveSubmission(null)
      resetVitalsMutation()
      setDraftSaved(vars.status === 'draft')
      qc.invalidateQueries({ queryKey: ['visits'] })
      qc.invalidateQueries({ queryKey: ['vitals'] })
      if (vars.status === 'completed') {
        setSelectedVisit(null)
        reset(EMPTY_VITALS)
        setNotTaken({})
      }
    },
    onError: () => setActiveSubmission(null),
    onSettled: () => setActiveSubmission(null),
  })

  useEffect(() => {
    const subscription = watch((_values, info) => {
      if (info.name && vitalsError) resetVitalsMutation()
    })
    return () => subscription.unsubscribe()
  }, [resetVitalsMutation, vitalsError, watch])

  const onSubmit = (values: VitalsForm, requestedStatus: 'draft' | 'completed') => {
    if (!selectedVisit) return
    setClientValidationError(null)
    setDraftSaved(false)
    resetVitalsMutation()

    if (requestedStatus === 'completed') {
      const missing = VITAL_NAMES.filter(vital => levels[vital] === 'required'
        && !(isMeasurement(vital) && notTaken[vital]?.trim())
        && ALL_VITALS[vital].fields.some(field => isBlank(values[field])))
      const hasAllergyInfo = !!values.known_no_allergies || !!(values.allergies && values.allergies.trim())
      if (missing.length > 0 || !hasAllergyInfo) {
        const missingLabels = [...missing.map(vital => ALL_VITALS[vital].label), ...(!hasAllergyInfo ? ['Allergies/KNA'] : [])]
        setClientValidationError(`${registeredVisits.find(v => v.id === selectedVisit.id)?.vitals_skip ? 'Not complete yet' : 'Cannot send to doctor'}. Complete: ${missingLabels.join(', ')}.`
          + (missing.some(isMeasurement) ? ' If one could not be taken, choose why below it.' : ''))
        setFocus(missing.length ? ALL_VITALS[missing[0]].fields.find(field => isBlank(values[field]))! : 'allergies')
        return
      }
    }

    setActiveSubmission(requestedStatus)
    const clean = (v: number | string | undefined) =>
      v === '' || v === undefined ? undefined : Number(v)
    submitVitals({
      visit_id: selectedVisit.id,
      bp_systolic: clean(values.bp_systolic),
      bp_diastolic: clean(values.bp_diastolic),
      temperature: clean(values.temperature) !== undefined ? fahrenheitToCelsius(clean(values.temperature)!) : undefined,
      weight: clean(values.weight),
      height: clean(values.height),
      spo2: clean(values.spo2),
      pulse: clean(values.pulse),
      respiratory_rate: clean(values.respiratory_rate),
      pain_score: clean(values.pain_score),
      blood_glucose: clean(values.blood_glucose),
      chief_complaint: values.chief_complaint || undefined,
      allergies: values.known_no_allergies ? 'None' : (values.allergies || undefined),
      known_no_allergies: values.known_no_allergies ?? false,
      general_condition: values.general_condition || undefined,
      level_of_consciousness: values.level_of_consciousness || undefined,
      nurse_notes: values.nurse_notes || undefined,
      not_taken: Object.fromEntries(Object.entries(notTaken).filter(([vital, reason]) => reason?.trim() && levels[vital as Measurement] !== 'hidden')),
      status: requestedStatus,
    })
  }

  /** Under an empty measurement that the department needs: the reason stands in for the value. */
  const whyNotTaken = (vital: Measurement) => {
    if (levels[vital] !== 'required' || isCompletedAlready) return null
    if (MEASUREMENTS[vital].fields.every(field => !isBlank(typed[field]))) return null
    const label = MEASUREMENTS[vital].label
    const reason = notTaken[vital]
    const other = reason !== undefined && !NOT_TAKEN_REASONS.includes(reason)
    const set = (value: string | undefined) => setNotTaken(current => ({ ...current, [vital]: value }))
    return (
      <div className="mt-1 space-y-1">
        <select aria-label={`${label} not taken, reason`} value={reason === undefined ? '' : other ? 'other' : reason}
          onChange={e => set(e.target.value === '' ? undefined : e.target.value === 'other' ? '' : e.target.value)}
          className="w-full rounded border border-gray-200 bg-white px-2 py-1 text-xs text-gray-700">
          <option value="">Not taken? Choose why</option>
          {NOT_TAKEN_REASONS.map(text => <option key={text} value={text}>{text}</option>)}
          <option value="other">Other reason…</option>
        </select>
        {other && (
          <input aria-label={`${label} not taken, other reason`} value={reason} maxLength={200} autoFocus
            onChange={e => set(e.target.value)} placeholder="Reason" className={inputCls(false)} />
        )}
      </div>
    )
  }

  const openPatient = (visit: Visit | null) => {
    setSelectedVisit(visit)
    reset(EMPTY_VITALS)
    setNotTaken({})
    setClientValidationError(null)
    setDraftSaved(false)
    if (vitalsError) resetVitalsMutation()
  }

  const submitWithStatus = (requestedStatus: 'draft' | 'completed') =>
    handleSubmit(values => onSubmit(values, requestedStatus), () => {
      // The field messages explain the refusal; drop banners left from an earlier attempt.
      setClientValidationError(null)
      setDraftSaved(false)
    })

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <PageHeader title="Nurse Station" note={<>{myDepts.length === 0 ? 'No department assigned' : myDepts.length === 1 ? `Department: ${myDepts[0].department_name}` : `${myDepts.length} departments assigned`}</>} />
        <div className="flex items-center gap-3">
          {myDepts.length > 1 && (
            <select aria-label="Department"
              value={activeDeptId ?? ''}
              onChange={e => { setActiveDeptId(e.target.value || undefined); setSelectedVisit(null) }}
              className="border border-gray-300 rounded-lg px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30"
            >
              <option value="">All departments</option>
              {myDepts.map(d => (
                <option key={d.department_id} value={d.department_id}>{d.department_name}</option>
              ))}
            </select>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* LEFT: Vitals */}
        <div className="space-y-4">
          {/* Awaiting Vitals — inline accordion form */}
          <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
            <div className="px-4 py-3 border-b border-gray-100 bg-gray-50">
              <h2 className="text-sm font-semibold text-gray-700">Awaiting Vitals ({registeredVisits.length})</h2>
            </div>
            <div className="divide-y divide-gray-100">
              <ListState list={nurseList} isEmpty={registeredVisits.length === 0} empty={
                <div className="p-8 text-center text-gray-400">
                  <svg className="w-10 h-10 mx-auto mb-2 text-gray-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                  All caught up!
                </div>
              } />
              {registeredVisits.map(v => (
                <div key={v.id}>
                  <button
                    onClick={() => openPatient(selectedVisit?.id === v.id ? null : v)}
                    className={`w-full text-left px-4 py-3 hover:bg-blue-50 transition-colors ${
                      selectedVisit?.id === v.id ? 'bg-blue-50 border-l-2 border-blue-500' : ''
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <div>
                        <div className="flex items-center gap-2 flex-wrap">
                          {v.token_no && (
                            <span className="text-xs font-bold text-gray-500 bg-gray-100 px-1.5 py-0.5 rounded">
                              #{v.token_no}
                            </span>
                          )}
                          <p className="font-medium text-gray-900 text-sm">{v.patient_name || 'Patient'}</p>
                          <PriorityBadge priority={v.priority} />
                          <VitalFlags flags={v.vital_flags} compact />
                        </div>
                        <PatientIdentityLine patient={v} />
                        <p className="text-xs text-gray-400 mt-0.5">
                          {v.department_name || ''}{v.department_name ? ' · ' : ''}{v.doctor_name ? `Dr. ${v.doctor_name}` : 'Unassigned'} · {new Date(v.created_at).toLocaleTimeString()}
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        {v.vitals_skip
                          ? <span className="text-xs bg-amber-100 text-amber-900 px-2 py-0.5 rounded-full">Sent without vitals</span>
                          : <span className="text-xs bg-blue-100 text-blue-700 px-2 py-0.5 rounded-full">Waiting</span>}
                        <svg
                          className={`w-4 h-4 text-gray-400 transition-transform ${selectedVisit?.id === v.id ? 'rotate-180' : ''}`}
                          fill="none" stroke="currentColor" viewBox="0 0 24 24"
                        >
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                        </svg>
                      </div>
                    </div>
                  </button>
                  {selectedVisit?.id === v.id && (
                    <form onSubmit={event => event.preventDefault()} className="px-5 pb-5 pt-3 bg-blue-50 border-t border-blue-100 space-y-4">
                      <PatientHeader patient={v} as="h2" title="Pre-vitals" editAllergies />
                      <VitalsSkippedNotice skip={v.vitals_skip} />
                      {isCompletedAlready && (
                        <div className="bg-green-50 border border-green-200 rounded-lg px-4 py-3 text-sm text-green-700">
                          Pre-vitals already completed for this visit and sent to the doctor.
                        </div>
                      )}
                      {clientValidationError && (
                        <div className="bg-amber-50 border border-amber-200 rounded-lg px-4 py-3 text-sm text-amber-800">
                          {clientValidationError}
                        </div>
                      )}
                      {draftSaved && (
                        <div className="bg-green-50 border border-green-200 rounded-lg px-4 py-3 text-sm text-green-700">
                          Draft saved successfully.
                        </div>
                      )}
                      {vitalsError && (
                        <div className="bg-red-50 border border-red-200 rounded-lg px-4 py-3 text-sm text-red-700">
                          {apiErrorMessage(vitalsError, 'Failed to save vitals. Please check the values and try again.')}
                        </div>
                      )}
                      {asks('blood_pressure') && (
                      <div>
                        <div className="grid grid-cols-2 gap-3">
                          <FormField labelClassName={LABEL} label={`Systolic BP (mmHg)${star('blood_pressure')}`} error={errors.bp_systolic?.message}>
                            <input {...register('bp_systolic')} type="number" placeholder="120" className={inputCls(!!errors.bp_systolic)} disabled={isCompletedAlready} />
                          </FormField>
                          <FormField labelClassName={LABEL} label={`Diastolic BP (mmHg)${star('blood_pressure')}`} error={errors.bp_diastolic?.message}>
                            <input {...register('bp_diastolic')} type="number" placeholder="80" className={inputCls(!!errors.bp_diastolic)} disabled={isCompletedAlready} />
                          </FormField>
                        </div>
                        {whyNotTaken('blood_pressure')}
                      </div>
                      )}
                      <div className="grid grid-cols-2 gap-3 empty:hidden">
                        {asks('temperature') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Temperature (°F)${star('temperature')}`} error={errors.temperature?.message}>
                            <input {...register('temperature')} type="number" step="0.1" placeholder="98.6" className={inputCls(!!errors.temperature)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('temperature')}
                        </div>
                        )}
                        {asks('spo2') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`SpO₂ (%)${star('spo2')}`} error={errors.spo2?.message}>
                            <input {...register('spo2')} type="number" placeholder="98" className={inputCls(!!errors.spo2)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('spo2')}
                        </div>
                        )}
                        {asks('pulse') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Pulse (bpm)${star('pulse')}`} error={errors.pulse?.message}>
                            <input {...register('pulse')} type="number" placeholder="72" className={inputCls(!!errors.pulse)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('pulse')}
                        </div>
                        )}
                        {asks('respiratory_rate') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Respiratory Rate (breaths/min)${star('respiratory_rate')}`} error={errors.respiratory_rate?.message}>
                            <input {...register('respiratory_rate')} type="number" placeholder="18" className={inputCls(!!errors.respiratory_rate)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('respiratory_rate')}
                        </div>
                        )}
                        {asks('weight') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Weight (kg)${star('weight')}`} error={errors.weight?.message}>
                            <input {...register('weight')} type="number" step="0.1" placeholder="70" className={inputCls(!!errors.weight)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('weight')}
                        </div>
                        )}
                        {asks('height') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Height (cm)${star('height')}`} error={errors.height?.message}>
                            <input {...register('height')} type="number" step="0.1" placeholder="170" className={inputCls(!!errors.height)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('height')}
                        </div>
                        )}
                        {asks('weight') && asks('height') && (
                        <div>
                          <p className="block text-xs font-medium text-gray-600 mb-1">BMI (auto-calculated)</p>
                          {liveBmi !== null ? (
                            <div className={`flex items-center gap-2 px-3 py-2 rounded-lg border text-sm font-semibold ${bmiCategory(liveBmi).cls}`}>
                              <span className="text-base">{liveBmi}</span>
                              <span className="text-xs font-medium">{bmiCategory(liveBmi).label}</span>
                            </div>
                          ) : (
                            <div className="px-3 py-2 rounded-lg border border-dashed border-gray-300 text-xs text-gray-400">
                              Enter weight &amp; height
                            </div>
                          )}
                          <p className="text-[11px] text-gray-400 mt-1">Server calculates the authoritative BMI on save.</p>
                        </div>
                        )}
                        {asks('blood_glucose') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Blood Glucose (mg/dL)${star('blood_glucose')}`} error={errors.blood_glucose?.message}>
                            <input {...register('blood_glucose')} type="number" step="0.1" placeholder="96" className={inputCls(!!errors.blood_glucose)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('blood_glucose')}
                        </div>
                        )}
                        {asks('pain_score') && (
                        <div>
                          <FormField labelClassName={LABEL} label={`Pain Score (0-10)${star('pain_score')}`} error={errors.pain_score?.message}>
                            <input {...register('pain_score')} type="number" min={0} max={10} placeholder="2" className={inputCls(!!errors.pain_score)} disabled={isCompletedAlready} />
                          </FormField>
                          {whyNotTaken('pain_score')}
                        </div>
                        )}
                      </div>
                      {asks('chief_complaint') && (
                      <FormField labelClassName={LABEL} label={`Chief Complaint${star('chief_complaint')}`} error={errors.chief_complaint?.message}>
                        <textarea {...register('chief_complaint')} rows={2} placeholder="e.g. Fever and cough for 2 days"
                          className={inputCls(!!errors.chief_complaint)} disabled={isCompletedAlready} />
                      </FormField>
                      )}
                      <div>
                        <label className="flex items-center gap-2 text-xs font-medium text-gray-600 mb-1">
                          <input type="checkbox" {...register('known_no_allergies')} disabled={isCompletedAlready} className="rounded" />
                          Known No Allergies (KNA) *
                        </label>
                          <FormField labelClassName={LABEL} label="Allergies *" error={errors.allergies?.message}>
                          <input {...register('allergies')} type="text" placeholder="e.g. Penicillin"
                            disabled={isCompletedAlready || !!watchKna}
                            className={inputCls(!!errors.allergies)} />
                        </FormField>
                      </div>
                      <div className="grid grid-cols-2 gap-3 empty:hidden">
                        {asks('general_condition') && (
                        <FormField labelClassName={LABEL} label={`General Condition${star('general_condition')}`} error={errors.general_condition?.message}>
                          <select {...register('general_condition')} className={inputCls(!!errors.general_condition)} disabled={isCompletedAlready}>
                            <option value="">Select…</option>
                            <option value="Stable">Stable</option>
                            <option value="Fair">Fair</option>
                            <option value="Distressed">Distressed</option>
                            <option value="Critical">Critical</option>
                          </select>
                        </FormField>
                        )}
                        {asks('level_of_consciousness') && (
                        <FormField labelClassName={LABEL} label={`Level of Consciousness${star('level_of_consciousness')}`} error={errors.level_of_consciousness?.message}>
                          <select {...register('level_of_consciousness')} className={inputCls(!!errors.level_of_consciousness)} disabled={isCompletedAlready}>
                            <option value="">Select…</option>
                            <option value="Alert">Alert</option>
                            <option value="Verbal">Responds to Verbal</option>
                            <option value="Pain">Responds to Pain</option>
                            <option value="Unresponsive">Unresponsive</option>
                          </select>
                        </FormField>
                        )}
                      </div>
                      {asks('nurse_notes') && (
                      <FormField labelClassName={LABEL} label={`Nurse Notes${star('nurse_notes')}`} error={errors.nurse_notes?.message}>
                        <textarea {...register('nurse_notes')} rows={2} placeholder="Additional observations…"
                          className={inputCls(!!errors.nurse_notes)} disabled={isCompletedAlready} />
                      </FormField>
                      )}
                      <div className="flex gap-3 pt-1">
                        <button type="button" onClick={() => openPatient(null)}
                          className="flex-1 border border-gray-300 text-gray-700 py-2 rounded-lg text-sm font-medium hover:bg-white">
                          Cancel
                        </button>
                        {!isCompletedAlready && (
                          <>
                            <button type="button" disabled={isPending} onClick={submitWithStatus('draft')}
                              className="flex-1 border border-primary text-primary py-2 rounded-lg text-sm font-medium hover:bg-white disabled:opacity-60">
                              {isPending && activeSubmission === 'draft' ? 'Saving…' : 'Save Draft'}
                            </button>
                            <button type="button" disabled={isPending} onClick={submitWithStatus('completed')}
                              className="flex-1 bg-primary text-white py-2 rounded-lg text-sm font-medium hover:bg-primary/90 disabled:opacity-60">
                              {isPending && activeSubmission === 'completed' ? 'Sending…' : v.vitals_skip ? 'Complete Vitals' : 'Complete & Send to Doctor'}
                            </button>
                          </>
                        )}
                      </div>
                      {maySkip && !v.vitals_skip && !isCompletedAlready && (
                        <button type="button" disabled={isPending} onClick={() => setSkipping(v)}
                          className="text-sm font-medium text-amber-900 underline disabled:opacity-60">
                          Care cannot wait: send to the doctor without vitals
                        </button>
                      )}
                    </form>
                  )}
                </div>
              ))}
            </div>
          </div>

        </div>

        {/* RIGHT: procedures and completed */}
        <div className="space-y-4">
          <ProcedureNurseQueue />
          {/* Completed Today — expandable */}
          <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
            <button
              onClick={() => setCompletedOpen(o => !o)}
              className="w-full px-4 py-3 flex items-center justify-between hover:bg-gray-50 transition-colors"
            >
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold text-gray-700">Completed Today</span>
                <span className="text-xs bg-green-100 text-green-700 px-2 py-0.5 rounded-full font-medium">{completedVisits.length}</span>
              </div>
              <svg
                className={`w-4 h-4 text-gray-400 transition-transform ${completedOpen ? 'rotate-180' : ''}`}
                fill="none" stroke="currentColor" viewBox="0 0 24 24"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </button>
            {completedOpen && (
              <div className="divide-y divide-gray-100 border-t border-gray-100">
                <ListState list={completedList} isEmpty={completedVisits.length === 0}
                  empty={<div className="p-6 text-center text-gray-400 text-sm">No completed visits yet today</div>} />
                {completedVisits.map(v => {
                  return (
                    <div key={v.id} className="flex items-center justify-between px-4 py-3">
                      <div>
                        <p className="font-medium text-gray-900 text-sm">{v.patient_name || 'Patient'}</p>
                        <PatientIdentityLine patient={v} />
                        <p className="text-xs text-gray-400 mt-0.5">
                          {v.doctor_name ? `Dr. ${v.doctor_name}` : ''}{v.doctor_name && v.department_name ? ' · ' : ''}{v.department_name || ''} · {new Date(v.created_at).toLocaleTimeString()}
                        </p>
                      </div>
                      <span className="ml-3 shrink-0"><StatusBadge kind="visit" status={visitStatus(v.status)} /></span>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {skipping && <SkipVitalsDialog visit={skipping} onClose={() => setSkipping(null)} />}
    </div>
  )
}

function inputCls(hasError: boolean) {
  return `w-full border ${hasError ? 'border-red-400' : 'border-gray-300'} rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary`
}
