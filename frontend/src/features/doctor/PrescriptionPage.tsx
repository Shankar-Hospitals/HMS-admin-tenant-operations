/**
 * Prescription Builder Page
 *
 * Route: /doctor/prescription/:visitId
 * Doctor adds medicines (name, dose, frequency, duration, route) + instructions
 * then saves → visit moves to prescription_done → billing queue
 */
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useForm, useFieldArray, Controller } from 'react-hook-form'
import { zodFormResolver } from '@/lib/zodFormResolver'
import { z } from 'zod'
import { visitService, consultationService, vitalsService } from '@/services/visitService'
import { prescriptionService, SAFETY_OVERRIDE_REQUIRED, type MedicineItemCreate, type SafetyWarning } from '@/services/clinicalService'
import SafetyWarningsDialog from './SafetyWarningsDialog'
import PatientSidebar from './PatientSidebar'
import { VitalsSkippedNotice } from '@/components/shared/SkipVitals'
import { useConsultationLayout } from './useConsultationLayout'
import TemplateBar from './TemplateBar'
import { usePrescriptionDraft } from './usePrescriptionDraft'
import { useLeaveGuard } from '@/lib/leaveGuard'
import PrescriptionVersionHistory from './PrescriptionVersionHistory'
import { templateService, type ClinicalTemplate } from '@/services/templateService'
import { masterDataService, type FormularyMedicineSearchResult, type LabTestMaster } from '@/services/masterDataService'
import CompleteConsultationDialog from '@/components/shared/CompleteConsultationDialog'
import PatientScreenControl from '@/features/patient-screen/PatientScreenControl'
import { clearPrescription, clearScreen, usePatientScreen } from '@/features/patient-screen/patientScreenStore'
import { usePatientScreenSetting } from '@/features/patient-screen/usePatientScreenSetting'
import PatientHeader from '@/components/shared/PatientHeader'
import PageHeader from '@/components/shared/PageHeader'

type AfterSave = 'leave' | 'display' | 'complete' | 'test' | 'amend'

function errorMessage(error: unknown, fallback: string): string {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })?.response
  const detail = response?.data?.detail
  const message = typeof detail === 'string' ? detail : fallback
  return response?.status ? `${message} (HTTP ${response.status})` : message
}

const saveErrorMessage = (error: unknown) => errorMessage(error, 'Prescription could not be saved.')
const completionErrorMessage = (error: unknown) => errorMessage(error, 'Consultation could not be completed.')

const PRESET_FREQUENCIES: { value: string; label: string }[] = [
  { value: 'OD',  label: 'OD — Once Daily' },
  { value: 'BD',  label: 'BD — Twice Daily' },
  { value: 'TID', label: 'TID — Three Times a Day' },
  { value: 'QID', label: 'QID — Four Times a Day' },
  { value: 'SOS', label: 'SOS — As Needed' },
  { value: 'QHS', label: 'QHS — Every Night at Bedtime' },
  { value: 'Q4H', label: 'Q4H — Every 4 Hours' },
  { value: 'Q6H', label: 'Q6H — Every 6 Hours' },
  { value: 'Q8H', label: 'Q8H — Every 8 Hours' },
]

const DOSE_OPTIONS = ['0', '½', '1', '2']
const SLOTS = ['M', 'A', 'E', 'N'] as const

/** Parses "1-0-1-0" → ['1','0','1','0']. Returns null if not in M-A-E-N format. */
function parseMaen(value: string): string[] | null {
  const parts = value.split('-')
  if (parts.length === 4 && parts.every(p => DOSE_OPTIONS.includes(p))) return parts
  return null
}

/**
 * M-A-E-N dosage picker. Renders four slot buttons (M / A / E / N)
 * each cycling through 0 → ½ → 1 → 2. The combined value is stored
 * as e.g. "1-0-1-0" in the form field.
 */
function DosagePicker({
  value,
  onChange,
}: {
  value: string
  onChange: (v: string) => void
}) {
  const parts = parseMaen(value) ?? ['1', '0', '1', '0']

  const cycle = (idx: number) => {
    const next = [...parts]
    const cur = DOSE_OPTIONS.indexOf(next[idx])
    next[idx] = DOSE_OPTIONS[(cur + 1) % DOSE_OPTIONS.length]
    onChange(next.join('-'))
  }

  return (
    <div className="flex items-center gap-1">
      {SLOTS.map((slot, idx) => (
        <button
          key={slot}
          type="button"
          onClick={() => cycle(idx)}
          className="flex flex-col items-center w-10 rounded-lg border border-gray-300 bg-gray-50 hover:bg-primary/10 hover:border-primary transition-colors py-1 select-none"
          title={`${slot}: click to change`}
        >
          <span className="text-[10px] font-semibold text-gray-400 leading-none">{slot}</span>
          <span className="text-sm font-bold text-gray-800 leading-tight mt-0.5">{parts[idx]}</span>
        </button>
      ))}
      <span className="text-xs text-gray-400 ml-1">{value}</span>
    </div>
  )
}
const ROUTES = ['oral', 'topical', 'IV', 'IM', 'SC', 'sublingual', 'inhaled', 'rectal']
const DURATIONS = ['1 day', '3 days', '5 days', '7 days', '10 days', '14 days', '1 month', 'Ongoing']

const FOOD_INSTRUCTIONS = ['Before Food', 'After Food', 'With Food', 'N/A'] as const

const medicineSchema = z.object({
  name: z.string().min(1, 'Select a medicine'),
  medicine_master_id: z.string().optional(),
  medicine_product_id: z.string().optional(),
  is_free_text: z.boolean().default(false),
  free_text_reason: z.string().optional(),
  strength: z.string().optional(),
  dosage_form: z.string().optional(),
  dose: z.string().min(1, 'Dose required'),
  frequency: z.string().min(1, 'Frequency required'),
  food_instruction: z.enum(FOOD_INSTRUCTIONS).default('N/A'),
  duration: z.string().min(1, 'Duration required'),
  quantity: z.string().optional(),
  quantity_override_reason: z.string().optional(),
  route: z.string().default('oral'),
  notes: z.string().optional(),
}).superRefine((item, ctx) => {
  if (item.medicine_product_id && item.is_free_text) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: 'Choose a formulary medicine or free text', path: ['medicine_product_id'] })
  }
  if (!item.medicine_product_id && !item.medicine_master_id && !item.is_free_text) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: 'Select a medicine or choose free text', path: ['medicine_product_id'] })
  }
  if (item.is_free_text && !item.free_text_reason?.trim()) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: 'Reason required for free-text medicine', path: ['free_text_reason'] })
  }
})

function MedicineSelector({ index, value, departmentId, setValue }: { index: number; value: string; departmentId?: string; setValue: (name: string, value: string | boolean) => void }) {
  const [query, setQuery] = useState(value ?? '')
  const { data = [] } = useQuery({
    queryKey: ['formulary-medicine-search', query, departmentId],
    queryFn: () => masterDataService.searchFormularyMedicines(query, departmentId),
    enabled: query.trim().length >= 2,
    staleTime: 30_000,
  })
  return <div className="relative"><input aria-label={`Drug name, medicine ${index + 1}`} autoFocus={!value} value={query} onChange={e => { setQuery(e.target.value); setValue(`medicines.${index}.medicine_product_id`, ''); setValue(`medicines.${index}.name`, e.target.value) }} placeholder="Search formulary generic, brand or composition" className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm" />{data.length > 0 && <div className="absolute z-10 left-0 right-0 mt-1 bg-white border border-gray-200 rounded-lg shadow-lg max-h-48 overflow-auto">{data.map((item: FormularyMedicineSearchResult) => <button type="button" key={item.medicine_product_id} className="block w-full text-left px-3 py-2 hover:bg-blue-50 text-sm" onClick={() => { setQuery(`${item.generic_name}${item.brand_name ? ` (${item.brand_name})` : ''} ${item.strength ?? ''} ${item.dosage_form_name}`); setValue(`medicines.${index}.name`, item.brand_name || item.generic_name); setValue(`medicines.${index}.medicine_product_id`, item.medicine_product_id); setValue(`medicines.${index}.medicine_master_id`, ''); setValue(`medicines.${index}.strength`, item.strength ?? ''); setValue(`medicines.${index}.dosage_form`, item.dosage_form_name); setValue(`medicines.${index}.is_free_text`, false); setValue(`medicines.${index}.free_text_reason`, ''); document.getElementById(`prescription-dose-${index}`)?.focus() }}><strong>{item.generic_name}</strong>{item.brand_name ? ` · ${item.brand_name}` : ''} · {item.strength || 'unspecified'} · {item.dosage_form_name}</button>)}</div>}</div>
}

const labTestSchema = z.object({
  test_id: z.string().min(1, 'Select a lab test'),
  test_name: z.string().optional(),
  test_code: z.string().optional(),
  notes: z.string().optional(),
})

function LabTestSelector({ index, value, excludeTestIds, setValue }: { index: number; value: string; excludeTestIds: string[]; setValue: (name: string, value: string) => void }) {
  const [query, setQuery] = useState(value ?? '')
  const { data = [] } = useQuery({
    queryKey: ['lab-test-search', query],
    queryFn: () => masterDataService.searchLabTests(query),
    enabled: query.trim().length >= 2,
    staleTime: 30_000,
  })
  const results = data.filter(item => !excludeTestIds.includes(item.id))
  return (
    <div className="relative">
      <input aria-label={`Lab test ${index + 1}`}
        value={query}
        onChange={e => { setQuery(e.target.value); setValue(`lab_tests.${index}.test_id`, ''); setValue(`lab_tests.${index}.test_name`, e.target.value) }}
        placeholder="Search lab test by code, name, or category"
        className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm"
      />
      {results.length > 0 && (
        <div className="absolute z-10 left-0 right-0 mt-1 bg-white border border-gray-200 rounded-lg shadow-lg max-h-48 overflow-auto">
          {results.map((item: LabTestMaster) => (
            <button
              type="button"
              key={item.id}
              className="block w-full text-left px-3 py-2 hover:bg-blue-50 text-sm"
              onClick={() => {
                setQuery(`${item.code} — ${item.name}`)
                setValue(`lab_tests.${index}.test_id`, item.id)
                setValue(`lab_tests.${index}.test_name`, item.name)
                setValue(`lab_tests.${index}.test_code`, item.code)
              }}
            >
              <strong>{item.code}</strong> · {item.name}{item.category ? ` · ${item.category}` : ''}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

const rxSchema = z.object({
  medicines: z.array(medicineSchema),
  instructions: z.string().optional(),
  lab_tests: z.array(labTestSchema),
}).superRefine((data, ctx) => {
  if (data.medicines.length === 0 && data.lab_tests.length === 0) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: 'Add at least one medicine or one lab test',
      path: ['_form'],
    })
  }
  const seenTestIds = new Set<string>()
  data.lab_tests.forEach((test, i) => {
    if (test.test_id && seenTestIds.has(test.test_id)) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, message: 'This test is already added to this order', path: ['lab_tests', i, 'test_id'] })
    }
    seenTestIds.add(test.test_id)
  })
})

type RxForm = z.infer<typeof rxSchema>

export default function PrescriptionPage() {
  const { visitId } = useParams<{ visitId: string }>()
  const navigate = useNavigate()
  // When the doctor comes back from here, we want to resume editing that consultation
  const backToConsultation = () => navigate('/doctor/consultation', { state: { resumeVisitId: visitId } })
  const qc = useQueryClient()
  const [showCompleteDialog, setShowCompleteDialog] = useState(false)
  const [completionSummary, setCompletionSummary] = useState<string | null>(null)

  const { data: visit } = useQuery({
    queryKey: ['visit', visitId],
    queryFn: () => visitService.get(visitId!),
    enabled: !!visitId,
  })

  // HMS-R035: vitals and earlier visits beside the medicines, and the buttons always in view.
  const { notesFirst } = useConsultationLayout()
  const { data: vitals } = useQuery({
    queryKey: ['visit-vitals', visitId],
    queryFn: () => vitalsService.get(visitId!).catch(() => null),
    enabled: !!visitId && notesFirst,
  })

  // HMS-R002: after completion the prescription is read-only; "Amend" unlocks it and a reason is required to save.
  const locked = visit?.status === 'CLOSED' || visit?.status === 'CONSULTATION_COMPLETED'
  const [amending, setAmending] = useState(false)
  const [amendReason, setAmendReason] = useState('')
  const [amended, setAmended] = useState(false)

  const {
    register,
    handleSubmit,
    control,
    reset,
    setValue,
    watch,
    getValues,
    formState: { errors },
  } = useForm<RxForm>({
    resolver: zodFormResolver(rxSchema),
    defaultValues: { medicines: [], lab_tests: [] },
  })

  const { fields, append, remove } = useFieldArray({ control, name: 'medicines' })
  const { fields: labFields, append: appendLab, remove: removeLab } = useFieldArray({ control, name: 'lab_tests' })

  const { data: existingPrescription, isSuccess: prescriptionLoaded, error: prescriptionLoadError } = useQuery({
    queryKey: ['prescription', visitId],
    queryFn: () => prescriptionService.get(visitId!),
    enabled: !!visitId,
    // Loaded fresh each time the page opens, then never again: a refetch would reset the form over unsaved medicines.
    staleTime: Infinity,
    gcTime: 0,
  })

  useEffect(() => {
    if (!existingPrescription) return
    reset({
      medicines: (existingPrescription.items ?? []).map(item => ({
        name: (item as typeof item & { medicine?: string }).medicine ?? item.name,
        medicine_master_id: item.medicine_master_id ?? '',
        medicine_product_id: item.medicine_product_id ?? '',
        is_free_text: existingPrescription.medicines?.[existingPrescription.items?.indexOf(item) ?? 0]?.is_free_text ?? (!item.medicine_product_id && !item.medicine_master_id),
        free_text_reason: existingPrescription.medicines?.[existingPrescription.items?.indexOf(item) ?? 0]?.free_text_reason ?? '',
        strength: item.strength ?? '',
        dosage_form: item.dosage_form ?? '',
        dose: item.dose ?? '',
        frequency: item.frequency ?? '1-0-1-0',
        food_instruction: (item.timing_relative_to_food ?? 'N/A') as typeof FOOD_INSTRUCTIONS[number],
        duration: item.duration ?? '',
        route: item.route ?? 'oral',
        quantity: item.quantity ?? '',
        quantity_override_reason: item.quantity_override_reason ?? '',
        notes: item.instructions ?? '',
      })),
      instructions: existingPrescription.instructions ?? '',
      lab_tests: (existingPrescription.lab_tests ?? []).map((t: Record<string, unknown>) => ({
        test_id: (t.test_id as string) ?? '',
        test_name: (t.test_name as string) ?? (t.test as string) ?? '',
        test_code: (t.test_code as string) ?? '',
        notes: (t.notes as string) ?? '',
      })),
    })
    savedForm.current = JSON.stringify(getValues())
  }, [existingPrescription, reset, getValues])

  // A-58: the patient window only ever shows the saved prescription, and only while this page is open.
  const savedForm = useRef<string | null>(null)
  const patientScreen = usePatientScreen()
  const { active: patientScreenOn } = usePatientScreenSetting()
  const [displayError, setDisplayError] = useState(false)
  useEffect(() => clearPrescription, [visitId])

  const hasUnsavedChanges = () => {
    if (savedForm.current !== null) return savedForm.current !== JSON.stringify(getValues())
    const { medicines, lab_tests, instructions } = getValues()
    return medicines.length > 0 || lab_tests.length > 0 || !!instructions?.trim()
  }

  // HMS-R024: medicines typed and not saved are kept as a draft and come back; they are not prescribed until saved.
  const formKey = (form: RxForm) => JSON.stringify({
    medicines: medicinesPayload(form).filter(m => m.medicine?.trim() || m.dose),
    lab_tests: form.lab_tests.map(t => [t.test_id, t.test_name ?? '', t.notes ?? '']).filter(t => t.some(Boolean)),
    instructions: form.instructions?.trim() ?? '',
  })
  const savedKey = () => formKey(savedForm.current !== null ? JSON.parse(savedForm.current) as RxForm : { medicines: [], lab_tests: [] })
  const { draft, error: draftError, keptAt, hasUnkept, keep, changed, pause, resume, loaded } = usePrescriptionDraft<RxForm>({
    visitId: visitId!, enabled: !!visit && !locked, read: getValues, keyOf: formKey, savedKey })
  // Nothing is typed before the saved prescription and the draft are on the screen, so neither can replace new text.
  const ready = locked || (!!draft.isSuccess && (prescriptionLoaded || !!prescriptionLoadError))
  const [restored, setRestored] = useState<{ at: string; by: string | null } | null>(null)
  const draftApplied = useRef(false)
  useEffect(() => {
    if (!ready || draftApplied.current || !draft.data) return
    draftApplied.current = true
    const form = draft.data.form as Partial<RxForm>
    reset({ medicines: form.medicines ?? [], lab_tests: form.lab_tests ?? [], instructions: form.instructions ?? '' })
    loaded(formKey(getValues()))
    setRestored({ at: draft.data.saved_at, by: draft.data.saved_by_name })
  // Once, when both are loaded; the form's own functions are not a reason to run again.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, draft.data])
  useEffect(() => {
    const subscription = watch(() => changed())
    return () => subscription.unsubscribe()
  }, [watch, changed])

  const [amendmentOpen, setAmendmentOpen] = useState(false)
  useLeaveGuard({
    hasUnsaved: () => (amending ? hasUnsavedChanges() : hasUnkept()),
    save: async () => {
      if (!amending) return keep()
      setAmendmentOpen(true)
      return false
    },
  })
  const discardTyped = () => {
    reset(savedForm.current !== null ? JSON.parse(savedForm.current) as RxForm : { medicines: [], lab_tests: [], instructions: '' })
    setRestored(null)
    void keep()
  }

  const cancelAmendment = () => {
    setAmendmentOpen(false)
    if (savedForm.current !== null) reset(JSON.parse(savedForm.current) as RxForm)
    resetSaveError()
    setAmending(false)
    setAmendReason('')
  }

  const saveAmendment = () => {
    // Taking every medicine off is a valid amendment; the form's own rule is for new prescriptions.
    const values = getValues()
    if (values.medicines.length === 0) return void submitPrescription(values, 'amend')
    return void handleSubmit(data => submitPrescription(data, 'amend'))()
  }

  const showToPatient = async () => {
    try {
      patientScreen.showPrescription(await prescriptionService.patientView(visitId!))
    } catch {
      setDisplayError(true)
    }
  }

  const displayToPatient = () => {
    setDisplayError(false)
    if (!patientScreen.open) void patientScreen.openScreen()
    if (savedForm.current !== null && !hasUnsavedChanges()) return showToPatient()
    return handleSubmit(data => submitPrescription(data, 'display'))()
  }

  // A-26: allergy / interaction warnings shown before saving; reasons are per item index.
  const [safety, setSafety] = useState<{ warnings: SafetyWarning[]; data: RxForm; after: AfterSave; snapshot: string } | null>(null)

  const medicinesPayload = (data: RxForm, reasons: Record<number, string> = {}): MedicineItemCreate[] =>
    data.medicines.map((item, index) => ({
        medicine: item.name,
        medicine_master_id: item.medicine_master_id?.trim() || undefined,
        medicine_product_id: item.medicine_product_id?.trim() || undefined,
        is_free_text: item.is_free_text,
        free_text_reason: item.free_text_reason?.trim() || undefined,
        strength: item.strength?.trim() || undefined,
        dosage_form: item.dosage_form?.trim() || undefined,
        dose: item.dose,
        frequency: item.frequency,
        duration: item.duration,
        route: item.route,
        quantity: item.quantity?.trim() || undefined,
        quantity_override_reason: item.quantity_override_reason?.trim() || undefined,
        instructions: item.notes?.trim() || undefined,
        timing_relative_to_food: item.food_instruction,
        safety_override_reason: reasons[index]?.trim() || undefined,
      }))

  // Compared as sent to the server: validated form data orders its keys differently from the raw form values.
  const medicinesChanged = (data: RxForm) => savedForm.current === null
    || JSON.stringify(medicinesPayload(JSON.parse(savedForm.current) as RxForm)) !== JSON.stringify(medicinesPayload(data))

  // A-61: the tests are saved first, then the patient leaves for them and the next one can be called.
  const { mutate: sendForTest, isPending: isSending, error: sendError, reset: resetSendError } = useMutation({
    mutationFn: () => visitService.sendForTest(visitId!),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['visits'] })
      clearScreen()
      navigate('/doctor/consultation')
    },
  })
  const saveAndSendForTest = () => {
    resetSendError()
    if (savedForm.current !== null && !hasUnsavedChanges()) return sendForTest()
    return void handleSubmit(data => submitPrescription(data, 'test'))()
  }

  // True from "Yes, Complete" until the save starts, while the form is validated and safety-checked.
  const [preparing, setPreparing] = useState(false)

  const { mutate: savePrescription, isPending, error: saveError, reset: resetSaveError } = useMutation({
    mutationFn: async ({ data, reasons, after }: { data: RxForm; reasons?: Record<number, string>; after: AfterSave; snapshot: string }) => (await pause(), after === 'amend') ? prescriptionService.update(visitId!, {
      // Unchanged medicines are left out, so advice can still be corrected while the pharmacy works on the order.
      medicines: medicinesChanged(data) ? medicinesPayload(data, reasons) : undefined,
      instructions: data.instructions ?? '',
      amendment_reason: amendReason.trim(),
    }) : prescriptionService.create({
      visit_id: visitId!,
      medicines: medicinesPayload(data, reasons),
      instructions: data.instructions,
      lab_tests: data.lab_tests?.length ? data.lab_tests.map(t => ({ test_id: t.test_id, notes: t.notes?.trim() || undefined })) : undefined,
    }),
    onSuccess: (_saved, { after, snapshot }) => {
      setSafety(null)
      savedForm.current = snapshot
      setRestored(null)
      resume(true)
      qc.invalidateQueries({ queryKey: ['visits'] })
      if (after === 'complete') {
        completeConsultation()
        return
      }
      if (after === 'amend') {
        setAmendmentOpen(false)
        setAmending(false)
        setAmendReason('')
        setAmended(true)
        qc.invalidateQueries({ queryKey: ['prescription-versions', visitId] })
        return
      }
      if (after === 'test') {
        sendForTest()
        return
      }
      if (after === 'display') {
        void showToPatient()
        return
      }
      navigate('/doctor/consultation')
    },
    onError: (error, variables) => {
      resume(false)
      // The server re-checks on save; show its blocking warnings if anything changed since the pre-check.
      const detail = (error as { response?: { data?: { detail?: { code?: string; warnings?: SafetyWarning[] } } } })
        ?.response?.data?.detail
      if (detail && typeof detail === 'object' && detail.code === SAFETY_OVERRIDE_REQUIRED) {
        setShowCompleteDialog(false)
        setSafety({ warnings: detail.warnings ?? [], data: variables.data, after: variables.after, snapshot: variables.snapshot })
      } else {
        setSafety(null)
      }
    },
  })

  // A-28: insert an Rx set or order set; inactive medicines/tests are left out and reported.
  const insertTemplate = async (template: ClinicalTemplate): Promise<string> => {
    const result = await templateService.apply(template.id)
    if (template.kind === 'rx_set') {
      result.items.forEach(raw => {
        const item = raw as Record<string, string | boolean | undefined>
        append({
          name: String(item.medicine ?? ''),
          medicine_master_id: String(item.medicine_master_id ?? ''),
          medicine_product_id: String(item.medicine_product_id ?? ''),
          is_free_text: Boolean(item.is_free_text),
          free_text_reason: String(item.free_text_reason ?? ''),
          strength: String(item.strength ?? ''),
          dosage_form: String(item.dosage_form ?? ''),
          dose: String(item.dose ?? ''),
          frequency: String(item.frequency ?? '1-0-1-0'),
          food_instruction: (item.timing_relative_to_food ?? 'N/A') as typeof FOOD_INSTRUCTIONS[number],
          duration: String(item.duration ?? ''),
          route: String(item.route ?? 'oral'),
          quantity: '',
          quantity_override_reason: '',
          notes: String(item.instructions ?? ''),
        })
      })
    } else {
      const existing = new Set(getValues('lab_tests').map(t => t.test_id))
      result.items.forEach(raw => {
        const test = raw as { test_id: string; test_name?: string; test_code?: string }
        if (!existing.has(test.test_id)) appendLab({ test_id: test.test_id, test_name: test.test_name ?? '', test_code: test.test_code ?? '', notes: '' })
      })
    }
    const parts = [`Inserted “${template.name}”.`]
    if (result.skipped.length) parts.push(`Left out (no longer active): ${result.skipped.map(x => x.medicine ?? x.test_name ?? 'item').join(', ')}.`)
    if (result.follow_up_days) parts.push(`Suggested follow-up: ${result.follow_up_days} days.`)
    return parts.join(' ')
  }

  const currentRxSet = (): Record<string, unknown> | string => {
    const medicines = getValues('medicines')
    if (!medicines.length) return 'Add at least one medicine before saving an Rx set.'
    return {
      items: medicinesPayload({ ...getValues(), medicines }).map(item => ({
        ...item, quantity: undefined, quantity_override_reason: undefined, safety_override_reason: undefined,
      })),
    }
  }

  const submitPrescription = async (data: RxForm, after: AfterSave = 'leave') => {
    resetSaveError()
    const snapshot = JSON.stringify(getValues())   // what is being saved; anything typed after this is still unsaved
    try {
      const check = await prescriptionService.safetyCheck({ visit_id: visitId!, items: medicinesPayload(data) })
      if (check.warnings.length) {
        setShowCompleteDialog(false)
        setSafety({ warnings: check.warnings, data, after, snapshot })
        return
      }
    } catch {
      // The pre-check is advisory; the save itself enforces the rules.
    }
    savePrescription({ data, after, snapshot })
  }

  // What was really saved, so the summary never claims a prescription that does not exist.
  const savedSummary = () => {
    const { medicines, lab_tests } = getValues()
    if (medicines.length) return 'Prescription finalized — document generation pending; available for reception printing when generated.'
    // If the saved prescription could not be loaded, an empty form proves nothing.
    const noneSaved = prescriptionLoaded || (prescriptionLoadError as { response?: { status?: number } } | null)?.response?.status === 404
    if (!noneSaved && savedForm.current === null) return 'Check the prescription in the patient history: it could not be loaded here.'
    return lab_tests.length ? 'Lab tests ordered. No medicines were prescribed.' : 'No medicines were prescribed.'
  }

  // Path A: after medicines/Lab orders are finalized, the doctor explicitly completes
  // the consultation. This is the only action that closes the Visit and creates routing.
  const { mutate: completeConsultation, isPending: isCompleting, error: completeError, reset: resetCompleteError } = useMutation({
    // A draft that was typed and taken back is removed first: the server does not complete over one.
    mutationFn: async () => { await keep(); return consultationService.update(visitId!, { status: 'completed' }) },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['visits'] })
      qc.invalidateQueries({ queryKey: ['visit', visitId] })
      setShowCompleteDialog(false)
      clearScreen()
      setCompletionSummary(savedSummary())
    },
    onError: (error) => {
      const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })?.response
      const detail = response?.data?.detail
      // Idempotent replay of an already-completed consultation is treated as success.
      if (response?.status === 400 && typeof detail === 'string' && /cannot be silently overwritten|already completed/i.test(detail)) {
        qc.invalidateQueries({ queryKey: ['visits'] })
        qc.invalidateQueries({ queryKey: ['visit', visitId] })
        setShowCompleteDialog(false)
        clearScreen()
        setCompletionSummary(savedSummary())
      }
    },
  })

  const startCompletion = () => {
    resetCompleteError()
    resetSaveError()
    // Unsaved medicines are validated first, so the doctor sees what is missing before confirming.
    if (hasUnsavedChanges()) return void handleSubmit(() => setShowCompleteDialog(true))()
    setShowCompleteDialog(true)
  }

  // Unsaved medicines are saved, with their safety checks, before the consultation closes.
  const confirmCompletion = async () => {
    if (!hasUnsavedChanges()) return completeConsultation()
    setPreparing(true)
    try {
      await handleSubmit(data => submitPrescription(data, 'complete'))()
    } finally {
      setPreparing(false)
    }
  }

  const busy = preparing || isPending || isCompleting || isSending

  return (
    completionSummary ? (
      <div className="p-6 max-w-4xl space-y-6">
        <div role="status" className="bg-emerald-50 border border-emerald-200 rounded-xl p-8 space-y-3">
          <h2 className="text-lg font-semibold text-emerald-800">Consultation completed</h2>
          <ul className="text-sm text-emerald-800 space-y-1 list-disc pl-5">
            <li>Consultation completed{visit ? ` for ${visit.patient_name}` : ''}.</li>
            <li>OPD Visit closed.</li>
            <li>Patient routing created.</li>
            <li>{completionSummary}</li>
          </ul>
          <button
            type="button"
            onClick={() => navigate('/doctor/consultation')}
            className="bg-primary text-white px-4 py-2 rounded-lg text-sm font-medium hover:bg-primary/90"
          >
            Back to Doctor queue
          </button>
        </div>
      </div>
    ) : (
    <div className={notesFirst ? 'p-4 sm:p-6 flex flex-col md:flex-row gap-6' : 'p-6 max-w-4xl'}>
      {notesFirst && visit && <PatientSidebar patientId={visit.patient_id} vitals={vitals} />}
      <div key="work" className={`space-y-6 ${notesFirst ? 'flex-1 min-w-0' : ''}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <PageHeader title="Prescription Builder" />
          {visit && (
            <p className="text-sm text-gray-500 mt-0.5">{visit.doctor_name && `Dr. ${visit.doctor_name.replace(/^dr\.?\s+/i, '')}`}</p>
          )}
        </div>
        <button onClick={backToConsultation} className="text-sm text-gray-500 hover:text-gray-700 flex items-center gap-1">
          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
          </svg>
          Back
        </button>
      </div>

      {visit && <PatientHeader patient={visit} as="h2" />}
      <VitalsSkippedNotice skip={visit?.vitals_skip} taken={vitals?.status === 'completed'} />

      {locked && (
        <div role="status" className="bg-emerald-50 border border-emerald-200 rounded-xl p-4 text-sm text-emerald-800 flex items-start justify-between gap-3">
          <p>
            {amended ? 'The amendment is saved. ' : 'The consultation is completed, so this prescription is locked. '}
            {existingPrescription ? 'Changes are saved as an amendment with a reason, and earlier versions are kept.'
              : 'It has no prescription. To prescribe now, see the patient in a new visit.'}
          </p>
          {existingPrescription && !amending && (
            <button type="button" onClick={() => { resetSaveError(); setAmended(false); setAmending(true) }}
              className="shrink-0 border border-emerald-700 text-emerald-800 px-3 py-1 rounded-lg text-xs font-medium hover:bg-emerald-100">
              Amend
            </button>
          )}
        </div>
      )}
      {locked && <PrescriptionVersionHistory visitId={visitId!} />}

      {restored && (
        <div role="alert" className="flex items-start justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          <p>
            <strong>Not prescribed yet.</strong> These entries were typed{restored.by ? ` by ${restored.by}` : ''} at {new Date(restored.at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })} and not saved. Check them, then save the prescription.
          </p>
          <button type="button" disabled={busy} onClick={discardTyped}
            className="shrink-0 rounded-lg border border-amber-700 px-3 py-1 text-xs font-medium hover:bg-amber-100">Discard them</button>
        </div>
      )}
      {!locked && draft.isError && (
        <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
          HMS could not check for medicines typed here earlier. <button type="button" onClick={() => { void draft.refetch() }} className="font-medium underline">Try again</button>
        </p>
      )}
      {draftError && (
        <div role="alert" className="flex items-start justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
          <p>{draftError} It is only on this screen: save the prescription, or discard it before you leave.</p>
          <button type="button" disabled={busy} onClick={discardTyped} className="shrink-0 rounded-lg border border-red-400 px-3 py-1 text-xs font-medium">Discard it</button>
        </div>
      )}
      {amendmentOpen && amending && (
        <p role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          The amendment is not saved. Save or cancel the amendment first.
        </p>
      )}

      <form onSubmit={handleSubmit(d => { if (!locked) return submitPrescription(d) })}>
        <fieldset disabled={locked ? !amending : !ready} className="space-y-5">
        <TemplateBar kinds={['rx_set', 'order_set']} label="Rx sets & order sets" onInsert={insertTemplate}
          saveKind="rx_set" saveLabel="Save medicines as Rx set" buildContent={currentRxSet} />
        <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
          <div className="px-5 py-3 bg-gray-50 border-b border-gray-200 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-gray-700">Medicines</h2>
            <button
              type="button"
              onClick={() => append({ name: '', medicine_master_id: '', medicine_product_id: '', is_free_text: false, free_text_reason: '', strength: '', dosage_form: '', dose: '', frequency: '1-0-1-0', food_instruction: 'N/A', duration: '5 days', quantity: '', route: 'oral' })}
              className="text-xs text-primary hover:underline font-medium flex items-center gap-1"
            >
              <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
              </svg>
              Add Medicine
            </button>
          </div>

          {errors.medicines?.root && (
            <p className="text-xs text-red-600 px-5 pt-2">{errors.medicines.root.message}</p>
          )}

          <div className="divide-y divide-gray-100">
            {fields.length === 0 ? (
              <p className="px-5 py-4 text-xs text-gray-400">No medicines added. Click "Add Medicine" to add.</p>
            ) : fields.map((field, i) => (
              <div key={field.id} className="px-5 py-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <span className="text-xs font-semibold text-gray-400 uppercase">Medicine {i + 1}</span>
                  <button type="button" onClick={() => remove(i)} aria-label={`Remove medicine ${i + 1}`} className="text-gray-400 hover:text-red-500">
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                    </svg>
                  </button>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div className="sm:col-span-2">
                    <p className="block text-xs font-medium text-gray-600 mb-1">Drug Name *</p>
                    <Controller control={control} name={`medicines.${i}.name`} render={({ field }) => <MedicineSelector index={i} value={field.value} departmentId={visit?.department_id} setValue={(name, value) => setValue(name as never, value as never)} />} />
                    <input type="hidden" {...register(`medicines.${i}.medicine_master_id`)} />
                    <input type="hidden" {...register(`medicines.${i}.medicine_product_id`)} />
                    <input type="hidden" {...register(`medicines.${i}.strength`)} />
                    <input type="hidden" {...register(`medicines.${i}.dosage_form`)} />
                    {errors.medicines?.[i]?.name && (
                      <p className="text-xs text-red-600 mt-0.5">{errors.medicines[i]?.name?.message}</p>
                    )}
                    <label className="mt-2 flex items-center gap-2 text-xs text-gray-600">
                      <input type="checkbox" {...register(`medicines.${i}.is_free_text`)} onChange={event => { setValue(`medicines.${i}.is_free_text`, event.target.checked); if (event.target.checked) { setValue(`medicines.${i}.medicine_product_id`, ''); setValue(`medicines.${i}.medicine_master_id`, '') } }} className="accent-primary" />
                      Use free-text medicine exception
                    </label>
                    {watch(`medicines.${i}.is_free_text`) && (
                      <>
                        <input aria-label={`Reason for free text, medicine ${i + 1}`} {...register(`medicines.${i}.free_text_reason`)} placeholder="Reason required for free-text medicine" className={rx_input(!!errors.medicines?.[i]?.free_text_reason)} />
                        {errors.medicines?.[i]?.free_text_reason && <p className="text-xs text-red-600 mt-0.5">{errors.medicines[i]?.free_text_reason?.message}</p>}
                      </>
                    )}
                  </div>

                  <div>
                    <label htmlFor={`prescription-dose-${i}`} className="block text-xs font-medium text-gray-600 mb-1">Dose *</label>
                    <input id={`prescription-dose-${i}`} {...register(`medicines.${i}.dose`)} placeholder="e.g. 500mg" className={rx_input(!!errors.medicines?.[i]?.dose)} />
                  </div>

                  <div className="sm:col-span-2">
                    <p className="block text-xs font-medium text-gray-600 mb-1">Frequency *</p>
                    <Controller
                      control={control}
                      name={`medicines.${i}.frequency`}
                      render={({ field }) => (
                        <FrequencyField value={field.value} onChange={field.onChange} />
                      )}
                    />
                  </div>

                  <div className="sm:col-span-2">
                    <p className="block text-xs font-medium text-gray-600 mb-1">Food Instruction</p>
                    <div className="flex flex-wrap gap-3">
                      {FOOD_INSTRUCTIONS.map(opt => (
                        <label key={opt} className="flex items-center gap-1.5 cursor-pointer">
                          <input
                            type="radio"
                            value={opt}
                            {...register(`medicines.${i}.food_instruction`)}
                            className="accent-primary"
                          />
                          <span className="text-sm text-gray-700">{opt}</span>
                        </label>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label htmlFor={`prescription-duration-${i}`} className="block text-xs font-medium text-gray-600 mb-1">Duration *</label>
                    <select id={`prescription-duration-${i}`} {...register(`medicines.${i}.duration`)} className={rx_input(false)}>
                      {DURATIONS.map(d => <option key={d} value={d}>{d}</option>)}
                    </select>
                  </div>

                  <div>
                    <label htmlFor={`prescription-quantity-${i}`} className="block text-xs font-medium text-gray-600 mb-1">Quantity</label>
                    <input id={`prescription-quantity-${i}`} {...register(`medicines.${i}.quantity`)} placeholder="e.g. 10" className={rx_input(!!errors.medicines?.[i]?.quantity)} />
                    <input aria-label={`Reason for changing the quantity, medicine ${i + 1}`} {...register(`medicines.${i}.quantity_override_reason`)} placeholder="Reason if overriding calculated quantity" className={`${rx_input(!!errors.medicines?.[i]?.quantity_override_reason)} mt-2`} />
                    {errors.medicines?.[i]?.quantity_override_reason && <p className="text-xs text-red-600 mt-0.5">{errors.medicines[i]?.quantity_override_reason?.message}</p>}
                  </div>

                  <div>
                    <label htmlFor={`prescription-route-${i}`} className="block text-xs font-medium text-gray-600 mb-1">Route</label>
                    <select id={`prescription-route-${i}`} {...register(`medicines.${i}.route`)} className={rx_input(false)}>
                      {ROUTES.map(r => <option key={r} value={r} className="capitalize">{r}</option>)}
                    </select>
                  </div>

                  <div className="sm:col-span-2">
                    <label htmlFor={`prescription-notes-${i}`} className="block text-xs font-medium text-gray-600 mb-1">Notes</label>
                    <input id={`prescription-notes-${i}`} {...register(`medicines.${i}.notes`)} placeholder="e.g. Take after food" className={rx_input(false)} />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Lab Tests: a completed visit's orders are with the lab and are not part of an amendment */}
        {!locked && <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
          <div className="px-5 py-3 bg-gray-50 border-b border-gray-200 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-gray-700">Lab Tests</h2>
              <p className="text-xs text-gray-600">The patient pays for these at the billing desk.</p>
            </div>
            <button
              type="button"
              onClick={() => appendLab({ test_id: '', test_name: '', test_code: '', notes: '' })}
              className="text-xs text-primary hover:underline font-medium flex items-center gap-1"
            >
              <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
              </svg>
              Add Test
            </button>
          </div>

          {labFields.length === 0 ? (
            <p className="px-5 py-4 text-xs text-gray-400">No lab tests added. Click "Add Test" to add.</p>
          ) : (
            <div className="divide-y divide-gray-100">
              {labFields.map((field, i) => (
                <div key={field.id} className="px-5 py-3">
                  <div className="flex flex-wrap items-center gap-3">
                    <div className="flex-1">
                      <LabTestSelector
                        index={i}
                        value={watch(`lab_tests.${i}.test_name`) ?? ''}
                        excludeTestIds={(watch('lab_tests') ?? []).filter((_, idx) => idx !== i).map(t => t.test_id).filter(Boolean)}
                        setValue={(name, value) => setValue(name as never, value as never)}
                      />
                      {errors.lab_tests?.[i]?.test_id && (
                        <p className="text-xs text-red-600 mt-0.5">{errors.lab_tests[i]?.test_id?.message}</p>
                      )}
                    </div>
                    <div className="flex-1">
                      <input aria-label={`Instructions, lab test ${i + 1}`}
                        {...register(`lab_tests.${i}.notes`)}
                        placeholder="Instructions / notes (optional)"
                        className={rx_input(false)}
                      />
                    </div>
                    <button aria-label={`Remove lab test ${i + 1}`} type="button" onClick={() => removeLab(i)} className="text-gray-400 hover:text-red-500 shrink-0">
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                      </svg>
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>}

        {/* Instructions */}
        <div className="bg-white rounded-xl border border-gray-200 p-5">
          <label htmlFor="prescription-general-instructions" className="block text-sm font-semibold text-gray-700 mb-2">General Instructions</label>
          <textarea id="prescription-general-instructions"
            {...register('instructions')}
            rows={3}
            placeholder="Diet, rest, follow-up instructions for the patient…"
            className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 resize-none"
          />
        </div>

        {/* Actions */}
        <PatientScreenControl visit={visit} />
        {displayError && (
          <p role="alert" className="text-sm text-red-700">The prescription could not be shown on the patient screen. Try again.</p>
        )}
        {Object.keys(errors).length > 0 && (
          <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
            {(errors as any)._form?.message ?? 'Not saved. Complete or remove the medicines and lab tests marked in red first.'}
          </p>
        )}
        {saveError && !safety && !showCompleteDialog && (
          <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{saveErrorMessage(saveError)}</p>
        )}
        {completeError && !showCompleteDialog && !completionSummary && (
          <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{completionErrorMessage(completeError)}</p>
        )}
        {sendError && (
          <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{errorMessage(sendError, 'The patient could not be sent for the test.')}</p>
        )}
        {amending && (
          <div className="space-y-2">
            <label className="block text-sm font-medium text-gray-700" htmlFor="rx-amendment-reason">Reason for amendment *</label>
            <textarea id="rx-amendment-reason" value={amendReason} onChange={e => setAmendReason(e.target.value)} rows={2} maxLength={1000}
              className={rx_input(false)} placeholder="For example: pharmacy is out of stock, strength corrected" />
            <div className="flex gap-3">
              <button type="button" disabled={busy} onClick={cancelAmendment}
                className="border border-gray-300 text-gray-700 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
                Cancel amendment
              </button>
              <button type="button" disabled={busy || amendReason.trim().length < 3} onClick={saveAmendment}
                className="bg-amber-700 text-white px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-amber-800 disabled:opacity-60">
                {isPending ? 'Saving…' : 'Save amendment'}
              </button>
            </div>
          </div>
        )}
        {!locked && <div className={`flex flex-wrap gap-3 ${notesFirst ? 'sticky bottom-0 z-10 rounded-xl border border-gray-200 bg-white px-4 py-3 shadow-[0_-4px_8px_-6px_rgba(0,0,0,0.25)]' : ''}`}>
          <button type="button" onClick={backToConsultation}
            className="border border-gray-300 text-gray-700 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
            Back
          </button>
          <button type="submit" disabled={busy}
            className="bg-primary text-white px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-primary/90 disabled:opacity-60">
            {isPending ? 'Saving…' : 'Save Prescription'}
          </button>
          {visit?.status === 'IN_CONSULTATION' && <button type="button" disabled={busy} onClick={saveAndSendForTest}
            title="Saves the lab tests, then moves the patient to Waiting for test so you can call the next one"
            className="border border-violet-600 text-violet-800 px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-violet-50 disabled:opacity-60">
            {isSending ? 'Sending…' : 'Save & send for test'}
          </button>}
          {patientScreenOn && <button type="button" disabled={busy} onClick={() => void displayToPatient()}
            title="Saves any changes, then shows the prescription on the patient screen"
            className="border border-primary text-primary px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-primary/5 disabled:opacity-60">
            Display to patient
          </button>}
          <button
            type="button"
            disabled={busy}
            onClick={startCompletion}
            className="bg-emerald-700 text-white px-6 py-2.5 rounded-lg text-sm font-medium hover:bg-emerald-800 disabled:opacity-60"
          >
            Complete Consultation
          </button>
        </div>}
        {!locked && keptAt && !draftError && <p className="text-xs text-gray-600">
          What you typed was kept at {keptAt.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}. It is not prescribed until you save.
        </p>}
        </fieldset>
      </form>
      <CompleteConsultationDialog
        open={showCompleteDialog}
        isSubmitting={busy}
        errorMessage={saveError ? saveErrorMessage(saveError) : completeError ? completionErrorMessage(completeError) : undefined}
        onCancel={() => { if (!busy) setShowCompleteDialog(false) }}
        onConfirm={() => void confirmCompletion()}
      />
      {safety && (
        <SafetyWarningsDialog
          key={safety.warnings.map(w => `${w.item_index}:${w.other}`).join('|')}
          warnings={safety.warnings}
          isSaving={isPending}
          onCancel={() => setSafety(null)}
          onConfirm={reasons => savePrescription({ data: safety.data, reasons, after: safety.after, snapshot: safety.snapshot })}
        />
      )}
      </div>
    </div>
    )
  )
}

function rx_input(hasError: boolean) {
  return `w-full border ${hasError ? 'border-red-400' : 'border-gray-300'} rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary`
}

/**
 * Combined frequency field: preset dropdown OR M-A-E-N picker.
 * If the current value looks like M-A-E-N (e.g. "1-0-1-0"), shows the picker.
 * Otherwise shows a preset dropdown with an option to switch to M-A-E-N mode.
 */
function FrequencyField({
  value,
  onChange,
}: {
  value: string
  onChange: (v: string) => void
}) {
  const isMaen = parseMaen(value) !== null

  return (
    <div className="space-y-1.5">
      {isMaen ? (
        <div className="space-y-1">
          <DosagePicker value={value} onChange={onChange} />
          <button
            type="button"
            onClick={() => onChange('OD')}
            className="text-xs text-primary hover:underline"
          >
            Switch to preset
          </button>
        </div>
      ) : (
        <div className="space-y-1">
          <select aria-label="Frequency" value={value} onChange={e => onChange(e.target.value)} className={rx_input(false)}>
            {PRESET_FREQUENCIES.map(f => (
              <option key={f.value} value={f.value}>{f.label}</option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => onChange('1-0-1-0')}
            className="text-xs text-primary hover:underline"
          >
            Use M-A-E-N dosage
          </button>
        </div>
      )}
    </div>
  )
}
