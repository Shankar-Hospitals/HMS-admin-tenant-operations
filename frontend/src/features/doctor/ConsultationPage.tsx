/**
 * Doctor Consultation Page
 *
 * Shows: patient info, vitals summary, SOAP notes form, ICD-10 diagnosis
 * Handles visits in WAITING_FOR_DOCTOR → "Call In" moves them to IN_CONSULTATION
 */
import { Fragment, useState, useEffect, useMemo, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useLocation } from 'react-router-dom'
import { useForm, useFieldArray } from 'react-hook-form'
import TemplateBar from './TemplateBar'
import { visitStatus } from '@/lib/visitStatus'
import type { ClinicalTemplate } from '@/services/templateService'
import { useLeaveGuard } from '@/lib/leaveGuard'
import { zodFormResolver } from '@/lib/zodFormResolver'
import { z } from 'zod'
import { visitService, vitalsService, consultationService } from '@/services/visitService'
import { patientService } from '@/services/patientService'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import type { Visit, Vitals, Consultation } from '@/types/common'
import BookFollowUpButton from '@/components/shared/BookFollowUpButton'
import OpinionAlerts from '@/features/opinions/OpinionAlerts'
import OpinionPanel from '@/features/opinions/OpinionPanel'
import ReferralPanel from '@/components/shared/ReferralPanel'
import VitalFlags from '@/components/shared/VitalFlags'
import CertificatesPanel from '@/features/certificates/CertificatesPanel'
import { ProcedureOrderPanel } from '@/features/procedures/ProcedurePanels'
import { masterDataService, type ICD10Code } from '@/services/masterDataService'
import CompleteConsultationDialog from '@/components/shared/CompleteConsultationDialog'
import CoverList from './CoverList'
import { SendForTest, WaitingForTestList } from './WaitingForTest'
import ConsultationVersionHistory from './ConsultationVersionHistory'
import PatientHistoryPanel from './PatientHistoryPanel'
import PatientSidebar from './PatientSidebar'
import VitalsSummary from './VitalsSummary'
import WithNurseList from './WithNurseList'
import { NoVitalsBadge, VitalsSkippedNotice } from '@/components/shared/SkipVitals'
import { useConsultationLayout } from './useConsultationLayout'
import PatientScreenControl from '@/features/patient-screen/PatientScreenControl'
import PicturePanel from '@/features/patient-screen/PicturePanel'
import { clearPicture, clearScreen, usePatientScreen } from '@/features/patient-screen/patientScreenStore'
import { usePatientScreenSetting } from '@/features/patient-screen/usePatientScreenSetting'
import PriorityBadge from '@/components/shared/PriorityBadge'
import ListState from '@/components/shared/ListState'
import FormField from '@/components/shared/FormField'
import PatientHeader, { PatientIdentityLine } from '@/components/shared/PatientHeader'
import StatusBadge from '@/components/shared/StatusBadge'
import PageHeader from '@/components/shared/PageHeader'

const NO_VISITS: Visit[] = []
const COMPLETED_STATUSES = 'CONSULTATION_COMPLETED,CLOSED'

const diagnosisList = z.array(z.object({
  code: z.string(),
  description: z.string(),
  master_id: z.string().optional(),
  free_text: z.boolean().optional(),
})).optional()

const consultSchema = z.object({
  chief_complaint: z.string().min(1, 'Required'),
  history: z.string().optional(),
  examination: z.string().optional(),
  notes: z.string().optional(),
  follow_up_date: z.string().optional(),
  diagnoses: diagnosisList,
  provisional_diagnoses: diagnosisList,   // A-47
  advice: z.string().optional(),   // A-47: printed on the prescription
  free_text_diagnosis_reason: z.string().optional(),
}).superRefine((data, ctx) => {
  for (const key of ['diagnoses', 'provisional_diagnoses'] as const) {
    if (data[key]?.some(d => !d.free_text && (!d.code.trim() || !d.master_id))) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: [key], message: 'Select an ICD-10 diagnosis from the results' })
    }
  }
  if ([...(data.diagnoses ?? []), ...(data.provisional_diagnoses ?? [])].some(d => d.free_text) && !data.free_text_diagnosis_reason?.trim()) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, path: ['free_text_diagnosis_reason'], message: 'Reason is required for free-text diagnosis' })
  }
})

type ConsultForm = z.infer<typeof consultSchema>
type DiagnosisList = 'diagnoses' | 'provisional_diagnoses'

function cleanDiagnoses(list: ConsultForm['diagnoses']) {
  const cleaned = (list ?? [])
    .filter(d => d.code?.trim() || d.description.trim())
    .map(d => d.free_text
      ? { description: d.description.trim(), free_text: true }
      : { code: d.code?.trim() ?? '', description: d.description.trim(), master_id: d.master_id, free_text: false })
  return cleaned.length > 0 ? cleaned : undefined
}

/** The consultation fields sent on save, completion and amendment. */
function consultationPayload(data: ConsultForm) {
  return {
    chief_complaint: data.chief_complaint,
    history: data.history,
    examination: data.examination,
    notes: data.notes,
    advice: data.advice?.trim() || undefined,
    follow_up_date: data.follow_up_date || undefined,
    diagnosis_icd10: cleanDiagnoses(data.diagnoses),
    provisional_diagnosis_icd10: cleanDiagnoses(data.provisional_diagnoses),
    free_text_diagnosis_reason: data.free_text_diagnosis_reason,
  }
}

function consultationErrorMessage(error: unknown): string {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown }; headers?: Record<string, string> } })?.response
  const detail = response?.data?.detail
  const message = typeof detail === 'string'
    ? detail
    : Array.isArray(detail)
      ? detail.map(item => typeof item === 'string' ? item : (item as { msg?: string })?.msg ?? 'Invalid value').join(' ')
      : 'Consultation could not be saved.'
  if (response?.status === 500) {
    const requestId = response.headers?.['x-request-id'] ?? response.headers?.['x-correlation-id']
    return `${message}${requestId ? ` Reference: ${requestId}` : ''}`
  }
  return response?.status ? `${message} (HTTP ${response.status})` : message
}

function callInErrorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : 'the server did not accept it'
}

/**
 * A completed consultation cannot be re-completed; the backend rejects the
 * replay with 400. Treat this specific case as an idempotent success so a
 * client-side retry (e.g. after a dropped response) never surfaces as an error.
 */
function isAlreadyCompletedReplay(error: unknown): boolean {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })?.response
  if (response?.status !== 400) return false
  const detail = response?.data?.detail
  return typeof detail === 'string' && /cannot be silently overwritten|already completed/i.test(detail)
}

function DiagnosisSelector({ list = 'diagnoses', index, value, setValue }: { list?: DiagnosisList; index: number; value: string; setValue: (name: `${DiagnosisList}.${number}.${'code' | 'description' | 'master_id' | 'free_text'}`, value: string | boolean) => void }) {
  const [query, setQuery] = useState(value ?? '')
  const [freeText, setFreeText] = useState(false)
  const { data = [] } = useQuery({
    queryKey: ['icd10-search', query],
    queryFn: () => masterDataService.searchIcd10(query),
    enabled: query.trim().length >= 2 && !freeText,
    staleTime: 30_000,
  })
  return (
    <div className="flex-1 relative">
      <input aria-label={`${list === 'diagnoses' ? 'Final' : 'Provisional'} diagnosis ${index + 1}`}
        value={query}
        onChange={e => { setQuery(e.target.value); setValue(`${list}.${index}.description`, e.target.value); setValue(`${list}.${index}.code`, ''); setValue(`${list}.${index}.master_id`, ''); setValue(`${list}.${index}.free_text`, freeText) }}
        placeholder={freeText ? 'Free-text diagnosis' : 'Search ICD-10 code or description'}
        className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm"
      />
      <div className="flex gap-2 mt-1">
        <button type="button" className="text-xs text-primary hover:underline" onClick={() => { setFreeText(false); setValue(`${list}.${index}.free_text`, false) }}>Controlled ICD-10</button>
        <button type="button" className="text-xs text-amber-700 hover:underline" onClick={() => { setFreeText(true); setQuery(''); setValue(`${list}.${index}.code`, 'FREE_TEXT'); setValue(`${list}.${index}.description`, ''); setValue(`${list}.${index}.free_text`, true) }}>Free-text diagnosis</button>
      </div>
      {!freeText && data.length > 0 && (
        <div className="absolute z-10 left-0 right-0 mt-1 bg-white border border-gray-200 rounded-lg shadow-lg max-h-48 overflow-auto">
          {data.map((item: ICD10Code) => <button type="button" key={item.id} className="block w-full text-left px-3 py-2 hover:bg-blue-50 text-sm" onClick={() => { setQuery(`${item.code} — ${item.description}`); setValue(`${list}.${index}.code`, item.code); setValue(`${list}.${index}.description`, item.description); setValue(`${list}.${index}.master_id`, item.id); setValue(`${list}.${index}.free_text`, false) }}><strong>{item.code}</strong> — {item.description}</button>)}
        </div>
      )}
    </div>
  )
}

export default function ConsultationPage() {
  const [selectedVisit, setSelectedVisit] = useState<Visit | null>(null)
  const [existingConsultation, setExistingConsultation] = useState<Consultation | null>(null)
  const [vitals, setVitals] = useState<Vitals | null>(null)
  const [completedOpen, setCompletedOpen] = useState(false)
  // HMS-R035: in the notes-first layout the open patient's vitals and history sit beside the notes, the patient lists
  // and the less used panels fold away, and the buttons stay in view. Everything works the same in both layouts.
  const layout = useConsultationLayout()
  const notesFirst = layout.notesFirst && selectedVisit !== null
  const [listsOpen, setListsOpen] = useState(false)
  const [moreOpen, setMoreOpen] = useState(false)
  const [nurseComplaint, setNurseComplaint] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<'consultation' | 'history'>('consultation')
  const [showCompleteDialog, setShowCompleteDialog] = useState(false)
  const [completionSummary, setCompletionSummary] = useState<{ patientName: string } | null>(null)
  const qc = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()

  // Waiting, and already with the doctor (called in, or saved but not yet completed): one request (HMS-R005)
  const openList = useQuery({
    queryKey: ['visits', 'doctor-open'],
    queryFn: () => visitService.list({ status: 'WAITING_FOR_DOCTOR,IN_CONSULTATION' }),
    refetchInterval: 30_000,
  })
  const { data: openVisits = NO_VISITS, refetch } = openList
  const inConsultationVisits = useMemo(() => openVisits.filter(v => v.status === 'IN_CONSULTATION'), [openVisits])
  const visits = openVisits.filter(v => v.status !== 'IN_CONSULTATION')

  // All statuses that come after consultation (completed for the day)
  // Only history: the doctor's own actions and its interval refresh it, live updates do not.
  const finishedList = useQuery({
    queryKey: ['visits', 'doctor-finished'],
    queryFn: () => visitService.list({ status: COMPLETED_STATUSES }),
    refetchInterval: 30_000,
  })
  const todayStr = new Date().toLocaleDateString('en-CA')
  const completedVisits = (finishedList.data ?? [])
    .filter(v => new Date(v.created_at).toLocaleDateString('en-CA') === todayStr)
    .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())

  const { data: patientHistory = [], isFetching: historyLoading } = useQuery({
    queryKey: ['patient-history', selectedVisit?.patient_id],
    queryFn: () => patientService.getHistory(selectedVisit!.patient_id),
    enabled: !!selectedVisit && activeTab === 'history',
  })

  const onUpdate = useRefreshSoon(refetch)
  useWebSocket('visit:update', message => {
    onUpdate()
    // HMS-R045: vitals taken while the patient is already here come onto the open chart.
    const { event, visit_id: id } = (message ?? {}) as { event?: string; visit_id?: string }
    if (event !== 'vitals_recorded' || !id || openVisitId.current !== id) return
    void vitalsService.get(id).then(taken => { if (openVisitId.current === id) setVitals(taken) }, () => undefined)
  })

  const {
    register,
    handleSubmit,
    control,
    reset,
    setValue,
    getValues,
    watch,
    formState: { errors },
  } = useForm<ConsultForm>({ resolver: zodFormResolver(consultSchema) })

  const { fields: diagFields, append: appendDiag, remove: removeDiag } = useFieldArray({
    control,
    name: 'diagnoses',
  })
  const { fields: provisionalFields, append: appendProvisional, remove: removeProvisional } = useFieldArray({
    control,
    name: 'provisional_diagnoses',
  })
  // A-47: a completed consultation opens read-only; "Amend" unlocks it and a reason is required to save.
  const [amending, setAmending] = useState(false)
  // True while a saved consultation is loading into the form, so nothing is edited or saved over a half-loaded form.
  const [loadingSaved, setLoadingSaved] = useState(false)
  const [amendReason, setAmendReason] = useState('')

  // A-28: consultation templates fill empty sections and add to filled ones; favourite diagnoses are appended.
  const SECTIONS = ['chief_complaint', 'history', 'examination', 'notes'] as const
  const insertTemplate = (template: ClinicalTemplate): string | void => {
    const content = template.content as Record<string, string | undefined>
    if (template.kind === 'diagnosis') {
      appendDiag({ code: content.code ?? '', description: content.description ?? '', master_id: '', free_text: false })
      return
    }
    SECTIONS.forEach(section => {
      const text = content[section]?.trim()
      if (!text) return
      const current = (watch(section) ?? '').trim()
      setValue(section, current ? `${current}\n${text}` : text, { shouldDirty: true })
    })
  }
  const currentConsultation = (): Record<string, unknown> | string => {
    const content = Object.fromEntries(SECTIONS.map(s => [s, (watch(s) ?? '').trim() || undefined]))
    return Object.values(content).some(Boolean) ? content : 'Write at least one section before saving a template.'
  }

  // The notes as last loaded or saved, to tell whether the doctor has typed anything since.
  const savedNotes = useRef<string | null>(null)
  // The visit on screen. Data that arrives late for another visit is dropped, never shown on this one.
  const openVisitId = useRef<string | null>(null)

  // Everything belonging to the previous patient is cleared before the next one opens.
  const openVisit = (v: Visit) => {
    openVisitId.current = v.id
    setSelectedVisit(v)
    setExistingConsultation(null)
    setVitals(null)
    setAmending(false)
    setAmendReason('')
    setActiveTab('consultation')
    setListsOpen(false)
    setMoreOpen(false)
    setNurseComplaint(null)
    resetSaveError()
    resetSendError()
    setSentNotice(null)
    resetFrom(null)
  }

  const selectVisit = async (v: Visit) => {
    openVisit(v)
    setLoadingSaved(false)
    const vData = await vitalsService.get(v.id).catch(() => null)
    if (openVisitId.current !== v.id) return
    setVitals(vData)
    startFromNurse(vData)
  }

  /** The complaint the nurse wrote down starts the doctor's own, unless the doctor was quicker. */
  function startFromNurse(recorded: Vitals | null) {
    const complaint = recorded?.chief_complaint?.trim()
    if (!complaint || getValues('chief_complaint')?.trim()) return
    const untouched = JSON.stringify(consultationPayload(getValues())) === savedNotes.current
    setValue('chief_complaint', complaint)
    setNurseComplaint(complaint)
    // Not the doctor's words yet, so opening and leaving a patient still saves nothing.
    if (untouched) savedNotes.current = JSON.stringify(consultationPayload(getValues()))
  }

  // Resume editing an already-saved consultation (coming back from PrescriptionPage)
  const resumeVisit = async (v: Visit) => {
    setCallInError(null)
    // Already open: reloading would discard what the doctor has typed.
    if (selectedVisit?.id === v.id) {
      setActiveTab('consultation')
      return
    }
    openVisit(v)
    setLoadingSaved(true)
    const [vData, consult] = await Promise.all([
      vitalsService.get(v.id).catch(() => null),
      consultationService.get(v.id).catch(() => null),
    ])
    if (openVisitId.current !== v.id) return
    setVitals(vData)
    setExistingConsultation(consult)
    resetFrom(consult)
    if (!consult && v.status === 'IN_CONSULTATION') startFromNurse(vData)
    setLoadingSaved(false)
  }

  // Always resets to explicit values: a bare reset() would restore the last consultation loaded here.
  function resetFrom(consult: Consultation | null) {
    const asForm = (list?: Consultation['diagnosis_icd10']) =>
      (list ?? []).map(d => ({ code: d.code ?? '', description: d.description, master_id: d.master_id ?? '', free_text: !!d.free_text }))
    reset({
      chief_complaint: consult?.chief_complaint ?? '',
      history: consult?.history ?? '',
      examination: consult?.examination ?? '',
      notes: consult?.notes ?? '',
      advice: consult?.advice ?? '',
      follow_up_date: consult?.follow_up_date ?? '',
      diagnoses: asForm(consult?.diagnosis_icd10),
      provisional_diagnoses: asForm(consult?.provisional_diagnosis_icd10),
      free_text_diagnosis_reason: '',
    })
    savedNotes.current = JSON.stringify(consultationPayload(getValues()))
  }

  // Auto-resume when navigated back from PrescriptionPage
  const resumedFor = useRef<string | null>(null)
  useEffect(() => {
    const resumeId = (location.state as { resumeVisitId?: string } | null)?.resumeVisitId
    // Once per navigation: the lists refresh often, and must not pull the doctor back to this patient.
    if (!resumeId || resumedFor.current === location.key) return
    const match = inConsultationVisits.find(v => v.id === resumeId)
    if (!match) return
    resumedFor.current = location.key
    // Clear navigation state so a page reload does not resume again
    window.history.replaceState({ ...window.history.state, usr: null }, '')   // keeps the router's own position
    resumeVisit(match)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inConsultationVisits, location.state, location.key])

  const [callingIn, setCallingIn] = useState<string | null>(null)
  const [callInError, setCallInError] = useState<string | null>(null)
  const { active: patientScreenOn } = usePatientScreenSetting()
  const showPatient = usePatientScreen(s => s.showPatient)
  useEffect(() => clearPicture, [selectedVisit?.id])
  const diagnosisCodes = [...new Set([...(watch('diagnoses') ?? []), ...(watch('provisional_diagnoses') ?? [])]
    .filter(d => d.code && !d.free_text).map(d => d.code))]

  // A-60: what the local model reads: the notes and the diagnosis wording, no patient details.
  const notesForPictures = () => [
    ...([['Chief complaint', 'chief_complaint'], ['History', 'history'], ['Examination', 'examination'], ['Notes', 'notes']] as const)
      .map(([label, field]) => [label, getValues(field)?.trim()]),
    ['Diagnosis', [...(getValues('provisional_diagnoses') ?? []), ...(getValues('diagnoses') ?? [])]
      .map(d => d.description).filter(Boolean).join(', ')],
  ].filter(([, value]) => value).map(([label, value]) => `${label}: ${value}`).join('\n')

  /** Saves what is written so far as a draft; nothing is required yet. */
  const saveNotes = async (visitId: string) => {
    const notes = consultationPayload(getValues())
    if (existingConsultation) {
      await consultationService.update(visitId, notes)
    } else if (Object.values(notes).some(Boolean)) {
      // Kept, so that a later save updates these notes instead of creating them twice.
      setExistingConsultation(await consultationService.create({ visit_id: visitId, ...notes }))
    }
    savedNotes.current = JSON.stringify(notes)
  }

  const hasUnsavedNotes = () => !!selectedVisit
    && JSON.stringify(consultationPayload(getValues())) !== savedNotes.current

  // A-62, A-63: typed notes are saved before another patient opens or the page closes. If that fails, they stay open.
  const [keepingNotes, setKeepingNotes] = useState(false)
  const [keptNotice, setKeptNotice] = useState<string | null>(null)
  const keeping = useRef<Promise<boolean> | null>(null)
  const keepNotes = (): Promise<boolean> => {
    if (keeping.current) return keeping.current   // already being saved: never create the notes twice
    const save = async () => {
      if (!selectedVisit || !hasUnsavedNotes()) return true
      if (isPending || isCompleting || isAmending || isSending) return false   // another save is on its way
      const whose = `${selectedVisit.patient_name ?? 'This patient'}'s`
      if (amending) {
        setCallInError(`${whose} amendment is not saved. Save or cancel the amendment first.`)
        return false
      }
      setKeepingNotes(true)
      try {
        await saveNotes(selectedVisit.id)
        setCallInError(null)
        setKeptNotice(`${whose} notes were saved.`)
        return true
      } catch (error) {
        setCallInError(`${whose} notes could not be saved, so they are still open: ${consultationErrorMessage(error)}`)
        return false
      } finally {
        setKeepingNotes(false)
      }
    }
    keeping.current = save().finally(() => { keeping.current = null })
    return keeping.current
  }
  const keepNotesThen = async (next: Visit, open: (v: Visit) => Promise<void>) => {
    setKeptNotice(null)
    if (selectedVisit?.id !== next.id && !(await keepNotes())) return
    await open(next)
  }
  useLeaveGuard({ hasUnsaved: hasUnsavedNotes, save: keepNotes })

  const callIn = async (v: Visit) => {
    setCallingIn(v.id)
    setCallInError(null)
    clearScreen()   // the previous patient's name never stays up for the next one
    let current = v
    try {
      const { status, consultation_started_at } = await visitService.updateStatus(v.id, 'IN_CONSULTATION')
      current = { ...v, status, consultation_started_at }
      if (patientScreenOn && consultation_started_at) {
        showPatient({ visit_id: v.id, name: v.patient_name ?? '', entered_at: consultation_started_at })
      }
      qc.invalidateQueries({ queryKey: ['visits'] })
    } catch (error) {
      // HMS-R043: this department sees patients after payment. Notes could not be saved either, so nothing opens.
      if ((error as { response?: { status?: number } }).response?.status === 402) {
        setCallInError(`${v.patient_name ?? 'The patient'} was not called in. ${callInErrorMessage(error)}`)
        setCallingIn(null)
        qc.invalidateQueries({ queryKey: ['visits'] })
        return
      }
      // The form still opens, so care is not blocked, but the doctor must know the patient still shows as waiting.
      setCallInError(`Call In for ${v.patient_name ?? 'this patient'} was not registered: ${callInErrorMessage(error)}. The patient may still show as waiting.`)
    }
    setCallingIn(null)
    // Call In pressed again after it failed: the form is already open, so only the visit is refreshed.
    if (selectedVisit?.id === v.id) setSelectedVisit(current)
    else await selectVisit(current)
  }

  // A-61: the patient is back from a test. The saved notes open again.
  const callBackIn = async (v: Visit) => {
    setCallingIn(v.id)
    setCallInError(null)
    setSentNotice(null)
    clearScreen()
    try {
      await visitService.callBackIn(v.id)
      if (patientScreenOn) {
        showPatient({ visit_id: v.id, name: v.patient_name ?? '', entered_at: new Date().toISOString() })
      }
      qc.invalidateQueries({ queryKey: ['visits'] })
      await resumeVisit(v)
    } catch (error) {
      setCallInError(`${v.patient_name ?? 'The patient'} was not called back in: ${callInErrorMessage(error)}.`)
    }
    setCallingIn(null)
  }

  // A-61: saves whatever is written so far (a chief complaint is not required yet), then frees the room.
  const [sentNotice, setSentNotice] = useState<string | null>(null)
  const { mutate: sendForTest, isPending: isSending, error: sendError, reset: resetSendError } = useMutation({
    mutationFn: async (note: string) => {
      const visitId = selectedVisit!.id
      await saveNotes(visitId)
      await visitService.sendForTest(visitId, note)
    },
    onSuccess: () => {
      setSentNotice(`${selectedVisit?.patient_name ?? 'The patient'} is waiting for a test. The notes are saved; you can call the next patient.`)
      clearScreen()
      openVisitId.current = null
      setSelectedVisit(null)
      setExistingConsultation(null)
      resetFrom(null)
      qc.invalidateQueries({ queryKey: ['visits'] })
    },
  })

  const { mutate: saveConsultation, isPending, error: saveError, reset: resetSaveError } = useMutation({
    mutationFn: (data: ConsultForm) => {
      const payload = { visit_id: selectedVisit!.id, ...consultationPayload(data) }
      // Use PATCH if consultation already exists (editing), POST if new
      return existingConsultation
        ? consultationService.update(selectedVisit!.id, payload)
        : consultationService.create(payload)
    },
    onSuccess: () => {
      savedNotes.current = JSON.stringify(consultationPayload(getValues()))   // nothing left to save on leaving
      qc.invalidateQueries({ queryKey: ['visits'] })
      navigate(`/doctor/prescription/${selectedVisit!.id}`)
    },
  })

  // Path B: complete the consultation directly from this page (no prescription/Lab order required).
  const { mutate: completeConsultation, isPending: isCompleting, error: completeError, reset: resetCompleteError } = useMutation({
    mutationFn: (data: ConsultForm) => {
      const payload = { visit_id: selectedVisit!.id, ...consultationPayload(data), status: 'completed' as const }
      return existingConsultation
        ? consultationService.update(selectedVisit!.id, payload)
        : consultationService.create(payload)
    },
    onSuccess: () => {
      const patientName = selectedVisit?.patient_name ?? 'Patient'
      qc.invalidateQueries({ queryKey: ['visits'] })
      setShowCompleteDialog(false)
      setCompletionSummary({ patientName })
      clearScreen()
      setSelectedVisit(null)
      setExistingConsultation(null)
      resetFrom(null)
    },
    onError: (error) => {
      if (isAlreadyCompletedReplay(error)) {
        const patientName = selectedVisit?.patient_name ?? 'Patient'
        qc.invalidateQueries({ queryKey: ['visits'] })
        setShowCompleteDialog(false)
        setCompletionSummary({ patientName })
        clearScreen()
        setSelectedVisit(null)
        setExistingConsultation(null)
        resetFrom(null)
      }
    },
  })

  const { mutate: saveAmendment, isPending: isAmending, error: amendError, reset: resetAmendError } = useMutation({
    mutationFn: (data: ConsultForm) => consultationService.update(selectedVisit!.id, {
      ...consultationPayload(data), status: 'amended', amendment_reason: amendReason.trim(),
    }),
    onSuccess: (consult) => {
      setExistingConsultation(consult)
      resetFrom(consult)
      setAmending(false)
      setAmendReason('')
      qc.invalidateQueries({ queryKey: ['consultation-versions', selectedVisit!.id] })
    },
  })

  // No switching patients while a save or call-in is on its way: its result belongs to the patient on screen.
  const queueLocked = isPending || isCompleting || isAmending || isSending || keepingNotes || callingIn !== null

  const isConsultationCompleted = existingConsultation?.status === 'completed' || existingConsultation?.status === 'amended'
  const isAmended = existingConsultation?.status === 'amended'

  const withDoctor = inConsultationVisits.filter(v => !v.test_wait)

  const saveFailure = saveError && (
    <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{consultationErrorMessage(saveError)}</p>
  )
  const sendForTestPart = (
    <>
      {sendError && <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{consultationErrorMessage(sendError)}</p>}
      <SendForTest disabled={isPending || isCompleting} sending={isSending} onSend={sendForTest} />
    </>
  )

  const patientLists = (
    <fieldset disabled={queueLocked} aria-label="Patient lists" className={`w-full min-w-0 space-y-3 ${notesFirst ? '' : 'md:w-60 lg:w-72 shrink-0'}`}>
      <div>
        <h2 className="text-sm font-semibold text-gray-700">
          Patients for Consultation
          {visits.length > 0 && (
            <span className="ml-1.5 text-xs bg-primary/10 text-primary-strong px-1.5 py-0.5 rounded-full font-medium">
              {visits.length}
            </span>
          )}
        </h2>
      </div>
      <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
        <div className="divide-y divide-gray-100">
          <ListState list={openList} isEmpty={visits.length === 0}
            empty={<div className="p-6 text-center text-gray-400 text-sm">No patients waiting</div>} />
          {visits.map(v => (
            <div
              key={v.id}
              className={`px-4 py-3 text-sm border-l-2 transition-colors ${
                selectedVisit?.id === v.id ? 'bg-blue-50 border-blue-500' : 'border-transparent hover:bg-gray-50'
              }`}
            >
              <div className="flex items-center gap-2 flex-wrap">
                {v.token_no && (
                  <span className="text-xs font-bold text-gray-500 bg-gray-100 px-1.5 py-0.5 rounded">#{v.token_no}</span>
                )}
                <span className="font-medium text-gray-900">{v.patient_name}</span>
                <PriorityBadge priority={v.priority} />
                <VitalFlags flags={v.vital_flags} compact />
                <NoVitalsBadge skip={v.vitals_skip} />
                {v.payment_notice && <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-semibold text-amber-900">{v.payment_notice === 'block' ? 'Not paid: send to billing' : 'Not paid'}</span>}
              </div>
              <PatientIdentityLine patient={v} />
              <p className="text-xs text-gray-400 mt-0.5">{v.doctor_name ? `Dr. ${v.doctor_name}` : ''}
                {v.department_name ? ` · ${v.department_name}` : ''}
              </p>
              <button
                onClick={() => keepNotesThen(v, callIn)}
                disabled={callingIn === v.id}
                className="mt-2 w-full flex items-center justify-center gap-1.5 px-3 py-1.5 bg-primary text-white rounded-lg text-xs font-medium hover:bg-primary/90 disabled:opacity-60"
              >
                {callingIn === v.id ? (
                  'Calling…'
                ) : (
                  <>
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
                    </svg>
                    Call In
                  </>
                )}
              </button>
            </div>
          ))}
        </div>
      </div>

      <WithNurseList alreadyHere={openVisits} />

      <WaitingForTestList visits={inConsultationVisits} selectedId={selectedVisit?.id} onOpen={v => keepNotesThen(v, resumeVisit)} onCallBackIn={v => keepNotesThen(v, callBackIn)} />

      {/* In Consultation — called in, or consultation saved but not yet completed */}
      {withDoctor.length > 0 && (
        <div className="bg-white rounded-xl border border-amber-200 overflow-hidden">
          <div className="px-4 py-2.5 bg-amber-50 border-b border-amber-200 flex items-center gap-2">
            <svg className="w-3.5 h-3.5 text-amber-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" />
            </svg>
            <span className="text-xs font-semibold text-amber-700">In Consultation</span>
            <span className="ml-auto text-xs bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded-full font-medium">{withDoctor.length}</span>
          </div>
          <div className="divide-y divide-amber-100">
            {withDoctor.map(v => (
              <button
                key={v.id}
                onClick={() => keepNotesThen(v, resumeVisit)}
                className={`w-full text-left px-4 py-3 hover:bg-amber-50 transition-colors text-sm ${
                  selectedVisit?.id === v.id ? 'bg-amber-50 border-l-2 border-amber-500' : ''
                }`}
              >
                <div className="flex items-center gap-2 flex-wrap">
                  {v.token_no && (
                    <span className="text-xs font-bold text-gray-500 bg-gray-100 px-1.5 py-0.5 rounded">#{v.token_no}</span>
                  )}
                  <span className="font-medium text-gray-900">{v.patient_name}</span>
                  <PriorityBadge priority={v.priority} />
                  <VitalFlags flags={v.vital_flags} compact />
                </div>
                <PatientIdentityLine patient={v} />
                <p className="text-xs text-amber-600 mt-0.5">In consultation — click to continue</p>
              </button>
            ))}
          </div>
        </div>
      )}

      <CoverList onTaken={() => { refetch() }} />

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
            <ListState list={finishedList} isEmpty={completedVisits.length === 0}
              empty={<div className="p-4 text-center text-gray-400 text-xs">No completed consultations yet today</div>} />
            {completedVisits.map(v => (
              <button type="button" key={v.id} onClick={() => keepNotesThen(v, resumeVisit)}
                className={`block w-full text-left px-4 py-3 hover:bg-gray-50 ${selectedVisit?.id === v.id ? 'bg-blue-50' : ''}`}>
                <p className="font-medium text-gray-900 text-sm">{v.patient_name}</p>
                <PatientIdentityLine patient={v} />
                <div className="flex items-center justify-between mt-0.5">
                  <p className="text-xs text-gray-400">{new Date(v.created_at).toLocaleTimeString()}</p>
                  <StatusBadge kind="visit" status={visitStatus(v.status)} />
                </div>
              </button>
            ))}
          </div>
        )}
      </div>
    </fieldset>
  )

  return (
    <div className="p-4 sm:p-6 flex flex-col md:flex-row gap-6">
      {/* Left: the patient lists, or the open patient's vitals and history (HMS-R035) */}
      {!notesFirst ? patientLists : (
        <PatientSidebar patientId={selectedVisit.patient_id} vitals={vitals}>
          <button type="button" aria-expanded={listsOpen} onClick={() => setListsOpen(o => !o)}
            className="w-full flex items-center justify-between rounded-xl border border-gray-200 bg-white px-4 py-2.5 text-sm font-semibold text-gray-700 hover:bg-gray-50">
            <span>Patient lists</span>
            <span className="text-xs font-medium text-gray-600">{visits.length} waiting</span>
          </button>
          {listsOpen && patientLists}
        </PatientSidebar>
      )}

      {/* Right: consultation form */}
      <div className="flex-1 min-w-0 space-y-5">
        <PatientScreenControl visit={selectedVisit} />
        {callInError && (
          <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{callInError}</p>
        )}
        <OpinionAlerts onOpenVisit={id => {
          const match = inConsultationVisits.find(v => v.id === id)
          if (match) void keepNotesThen(match, match.test_wait ? callBackIn : resumeVisit).then(() => setMoreOpen(true))
        }} />
        {keptNotice && <p role="status" className="text-sm text-emerald-800">{keptNotice}</p>}
        <div className="flex flex-wrap items-center justify-between gap-3">
          {selectedVisit
            ? <PatientHeader patient={selectedVisit} title="Consultation" editAllergies />
            : <PageHeader title="Doctor Consultation" />}
          {!selectedVisit && layout.canChoose && (
            <button type="button" disabled={layout.saving} onClick={layout.toggle}
              className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60">
              {layout.notesFirst ? 'Go back to the earlier layout' : 'Try the new layout'}
            </button>
          )}
          {selectedVisit && !notesFirst && (
            <div className="flex rounded-lg border border-gray-200 overflow-hidden text-sm font-medium">
              <button
                onClick={() => setActiveTab('consultation')}
                className={`px-4 py-1.5 transition-colors ${activeTab === 'consultation' ? 'bg-primary text-white' : 'bg-white text-gray-600 hover:bg-gray-50'}`}
              >
                Consultation
              </button>
              <button
                onClick={() => setActiveTab('history')}
                className={`px-4 py-1.5 transition-colors border-l border-gray-200 ${activeTab === 'history' ? 'bg-primary text-white' : 'bg-white text-gray-600 hover:bg-gray-50'}`}
              >
                Patient History
              </button>
            </div>
          )}
        </div>
        {layout.failed && !selectedVisit && <p role="alert" className="text-sm text-red-700">The layout could not be changed. Try again.</p>}
        {selectedVisit && <VitalFlags flags={vitals?.flags ?? selectedVisit.vital_flags} />}
        {selectedVisit && <VitalsSkippedNotice skip={selectedVisit.vitals_skip} taken={vitals?.status === 'completed'} />}

        {!selectedVisit && completionSummary ? (
          <div role="status" className="bg-emerald-50 border border-emerald-200 rounded-xl p-8 space-y-3">
            <h2 className="text-lg font-semibold text-emerald-800">Consultation completed</h2>
            <ul className="text-sm text-emerald-800 space-y-1 list-disc pl-5">
              <li>Consultation completed for {completionSummary.patientName}.</li>
              <li>OPD visit closed.</li>
              <li>Patient routing created.</li>
              <li>Document generation pending — available for reception printing when generated.</li>
            </ul>
            <button
              type="button"
              onClick={() => setCompletionSummary(null)}
              className="bg-primary text-white px-4 py-2 rounded-lg text-sm font-medium hover:bg-primary/90"
            >
              Back to Doctor queue
            </button>
          </div>
        ) : !selectedVisit ? (
          <div className="bg-white rounded-xl border border-gray-200 p-12 text-center text-gray-400">
            {sentNotice ? <p role="status" className="text-violet-800">{sentNotice}</p> : 'Select a patient from the list to begin consultation'}
          </div>
        ) : activeTab === 'history' && !notesFirst ? (
          <PatientHistoryPanel history={patientHistory} loading={historyLoading} />
        ) : (
          <Fragment key={selectedVisit.id}>
            {notesFirst && (
              <button type="button" aria-expanded={moreOpen} onClick={() => setMoreOpen(o => !o)}
                className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50">
                {moreOpen ? 'Hide' : 'More'}: opinion, referral, certificates, procedures
              </button>
            )}
            {/* Folded away, not removed: an unfinished certificate or opinion request is still there. */}
            <div className={notesFirst && !moreOpen ? 'hidden' : 'space-y-5 empty:hidden'}>
              <OpinionPanel visitId={selectedVisit.id} doctorId={selectedVisit.doctor_id} canAsk={selectedVisit.status === 'IN_CONSULTATION'} saveNotes={keepNotes} />
              <ReferralPanel visitId={selectedVisit.id} doctorId={selectedVisit.doctor_id} />
              <CertificatesPanel visitId={selectedVisit.id} patientId={selectedVisit.patient_id} canIssue canSign canCancel />
              <ProcedureOrderPanel visitId={selectedVisit.id} />
            </div>
            {isConsultationCompleted && (
              <div role="status" className="bg-emerald-50 border border-emerald-200 rounded-xl p-4 text-sm text-emerald-800 space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <p>
                    {isAmended && (
                      <span className="mr-2 text-xs bg-amber-100 text-amber-800 px-2 py-0.5 rounded-full font-semibold border border-amber-200">Amended</span>
                    )}
                    This consultation is completed and the Visit is closed. Changes are saved as an amendment with a reason, and earlier versions are kept.
                  </p>
                  {!amending && (
                    <div className="flex shrink-0 gap-2">
                      <button type="button" onClick={() => { resetAmendError(); setAmending(true) }}
                        className="border border-emerald-700 text-emerald-800 px-3 py-1 rounded-lg text-xs font-medium hover:bg-emerald-100">
                        Amend
                      </button>
                      <button type="button" onClick={() => navigate(`/doctor/prescription/${selectedVisit.id}`)}
                        className="border border-emerald-700 text-emerald-800 px-3 py-1 rounded-lg text-xs font-medium hover:bg-emerald-100">
                        Open prescription
                      </button>
                    </div>
                  )}
                </div>
              </div>
            )}
            {isConsultationCompleted && <ConsultationVersionHistory visitId={selectedVisit.id} />}
            {vitals && !notesFirst && <VitalsSummary vitals={vitals} />}

            {/* SOAP form */}
            <form onSubmit={handleSubmit(d => saveConsultation(d))} className="space-y-5 bg-white rounded-xl border border-gray-200 p-6">
              <fieldset disabled={loadingSaved || keepingNotes || isPending || (isConsultationCompleted && !amending)} aria-busy={loadingSaved} className="space-y-5">
              {!notesFirst && saveFailure}
              <TemplateBar kinds={['consultation', 'diagnosis']} label="Templates & favourites" onInsert={insertTemplate}
                saveKind="consultation" saveLabel="Save as my template" buildContent={currentConsultation} />
              <FormField label="Chief Complaint *" error={errors.chief_complaint?.message}>
                <textarea {...register('chief_complaint')} rows={2}
                  className={txtCls(!!errors.chief_complaint)}
                  placeholder="What brings the patient in today?" />
                {nurseComplaint && watch('chief_complaint') === nurseComplaint
                  ? <p className="mt-1 text-xs text-gray-600">Written by the nurse. Change it as needed.</p> : null}
              </FormField>

              <FormField label="History of Present Illness">
                <textarea {...register('history')} rows={3}
                  className={txtCls(false)}
                  placeholder="Onset, duration, progression, associated symptoms…" />
              </FormField>

              <FormField label="Examination Findings">
                <textarea {...register('examination')} rows={3}
                  className={txtCls(false)}
                  placeholder="Physical examination observations…" />
              </FormField>

              {/* A-47: provisional (working) and final ICD-10 diagnoses */}
              {([
                { list: 'provisional_diagnoses', label: 'Provisional Diagnosis (ICD-10)', fields: provisionalFields, append: appendProvisional, remove: removeProvisional },
                { list: 'diagnoses', label: 'Final Diagnosis (ICD-10)', fields: diagFields, append: appendDiag, remove: removeDiag },
              ] as const).map(({ list, label, fields, append, remove }) => (
                <div key={list}>
                  <div className="flex items-center justify-between mb-2">
                    <p className="text-sm font-medium text-gray-700">{label}</p>
                    <button type="button" onClick={() => append({ code: '', description: '' })}
                      aria-label={list === 'diagnoses' ? 'Add diagnosis' : 'Add provisional diagnosis'}
                      className="text-xs text-primary hover:underline font-medium">
                      + Add Diagnosis
                    </button>
                  </div>
                  <div className="space-y-2">
                    {fields.map((field, i) => (
                      <div key={field.id} className="flex gap-2 items-start">
                        <input type="hidden" {...register(`${list}.${i}.code`)} />
                        <input type="hidden" {...register(`${list}.${i}.master_id`)} />
                        <input type="hidden" {...register(`${list}.${i}.free_text`)} />
                        <DiagnosisSelector list={list} index={i} value={[watch(`${list}.${i}.code`), watch(`${list}.${i}.description`)].filter(Boolean).join(' — ')} setValue={setValue} />
                        <button type="button" onClick={() => remove(i)} aria-label="Remove diagnosis"
                          className="text-gray-400 hover:text-red-500 mt-2">
                          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
              {[...diagFields.map((_, i) => watch(`diagnoses.${i}.free_text`)), ...provisionalFields.map((_, i) => watch(`provisional_diagnoses.${i}.free_text`))].some(Boolean) && (
                <textarea aria-label="Reason for using free-text diagnosis" {...register('free_text_diagnosis_reason')} rows={2} placeholder="Reason for using free-text diagnosis (required)" className="w-full border border-amber-300 rounded-lg px-3 py-2 text-sm bg-amber-50" />
              )}

              <FormField label="Advice">
                <textarea {...register('advice')} rows={2}
                  className={txtCls(false)}
                  placeholder="Diet, rest, warning signs: printed on the prescription" />
              </FormField>

              <FormField label="Clinical Notes / Instructions">
                <textarea {...register('notes')} rows={2}
                  className={txtCls(false)}
                  placeholder="Additional notes for the patient file…" />
              </FormField>

              <FormField label="Follow-up Date">
                <div className="flex flex-wrap items-center gap-3">
                  <input aria-label="Follow-up date" {...register('follow_up_date')} type="date"
                    className="border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 w-48" />
                  {selectedVisit && (
                    <BookFollowUpButton visitId={selectedVisit.id} disabled={!watch('follow_up_date')} />
                  )}
                </div>
                <p className="mt-1 text-xs text-gray-500">Save the consultation first; the follow-up is booked on the saved date.</p>
              </FormField>

              {amending ? (
                <div className="space-y-2 pt-2 border-t border-gray-100">
                  {amendError && <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{consultationErrorMessage(amendError)}</p>}
                  <label className="block text-sm font-medium text-gray-700" htmlFor="amendment-reason">Reason for amendment *</label>
                  <textarea id="amendment-reason" value={amendReason} onChange={e => setAmendReason(e.target.value)} rows={2} maxLength={1000}
                    className={txtCls(false)} placeholder="For example: lab report received, diagnosis revised" />
                  <div className="flex gap-3">
                    <button type="button" disabled={isAmending}
                      onClick={() => { setAmending(false); setAmendReason(''); resetFrom(existingConsultation) }}
                      className="border border-gray-300 text-gray-700 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
                      Cancel amendment
                    </button>
                    <button type="button" disabled={isAmending || !amendReason.trim()}
                      onClick={handleSubmit(d => saveAmendment(d))}
                      className="bg-amber-700 text-white px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-amber-800 disabled:opacity-60">
                      {isAmending ? 'Saving…' : 'Save amendment'}
                    </button>
                  </div>
                </div>
              ) : !isConsultationCompleted && (
              <>
              {notesFirst && sendForTestPart}
              <div className={`flex flex-wrap gap-3 border-t border-gray-100 ${notesFirst ? 'sticky bottom-0 z-10 -mx-6 -mb-6 rounded-b-xl bg-white px-6 py-3 shadow-[0_-4px_8px_-6px_rgba(0,0,0,0.25)]' : 'pt-2'}`}>
                  {notesFirst && saveError && <div className="w-full">{saveFailure}</div>}
                  <button type="button" onClick={() => { setCallInError(null); setSelectedVisit(null) }}
                    className="border border-gray-300 text-gray-700 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
                    Cancel
                  </button>
                  <button type="submit" disabled={isPending || isCompleting || isSending}
                    className="bg-primary text-white px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-primary/90 disabled:opacity-60">
                    {isPending ? 'Saving…' : 'Save & Write Prescription →'}
                  </button>
                  <button
                    type="button"
                    disabled={isPending || isCompleting || isSending}
                    onClick={handleSubmit(() => { resetCompleteError(); setShowCompleteDialog(true) })}
                    className="bg-emerald-700 text-white px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-emerald-800 disabled:opacity-60"
                  >
                    Complete Consultation
                  </button>
                </div>
              </>
              )}
              {!isConsultationCompleted && !notesFirst && sendForTestPart}
              </fieldset>
            </form>
            {!isConsultationCompleted && <PicturePanel key={selectedVisit.id} codes={diagnosisCodes} getNotes={notesForPictures} />}
            <CompleteConsultationDialog
              open={showCompleteDialog}
              isSubmitting={isCompleting}
              errorMessage={completeError ? consultationErrorMessage(completeError) : undefined}
              onCancel={() => { if (!isCompleting) setShowCompleteDialog(false) }}
              onConfirm={handleSubmit(d => completeConsultation(d))}
            />
          </Fragment>
        )}
      </div>
    </div>
  )
}

function txtCls(hasError: boolean) {
  return `w-full border ${hasError ? 'border-red-400' : 'border-gray-300'} rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary resize-none`
}
