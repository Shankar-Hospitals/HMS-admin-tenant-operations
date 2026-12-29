import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CERTIFICATE_LABELS, certificateService, download,
  type CertificateKind, type ConsentForm, type MedicalCertificate,
} from '@/services/certificateService'
import SignaturePad from './SignaturePad'

const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'

function detail(err: unknown, fallback: string) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : fallback
}

function formatDate(value?: string | null) {
  return value ? new Date(`${value}T00:00:00`).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : ''
}

function StatusBadge({ status }: { status: string }) {
  const cls = status === 'CANCELLED' ? 'bg-red-100 text-red-800'
    : status === 'PENDING_SIGNATURE' ? 'bg-amber-100 text-amber-800' : 'bg-emerald-100 text-emerald-800'
  const label = status === 'PENDING_SIGNATURE' ? 'Awaiting signature' : status.charAt(0) + status.slice(1).toLowerCase()
  return <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${cls}`}>{label}</span>
}

function CancelWithReason({ label, onCancel, pending }: { label: string; onCancel: (reason: string) => void; pending: boolean }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  if (!open) return <button type="button" className="text-xs text-red-700 underline" onClick={() => setOpen(true)}>{label}</button>
  return (
    <span className="flex items-center gap-1">
      <input aria-label="Reason for cancelling" placeholder="Reason" value={reason} onChange={e => setReason(e.target.value)} className={inputCls} />
      <button type="button" disabled={reason.trim().length < 3 || pending} onClick={() => onCancel(reason.trim())}
        className="rounded bg-red-700 px-2 py-1 text-xs text-white disabled:opacity-50">Confirm cancel</button>
      <button type="button" className="text-xs underline" onClick={() => setOpen(false)}>Keep</button>
    </span>
  )
}

function IssueCertificateForm({ visitId, onDone }: { visitId: string; onDone: () => void }) {
  const [kind, setKind] = useState<CertificateKind>('sick_leave')
  const [templateId, setTemplateId] = useState('')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [diagnosis, setDiagnosis] = useState('')
  const [addressedTo, setAddressedTo] = useState('')
  const [remarks, setRemarks] = useState('')
  const { data: templates = [] } = useQuery({ queryKey: ['certificate-templates', kind], queryFn: () => certificateService.templates(kind) })
  const issue = useMutation({
    mutationFn: () => certificateService.issue({
      visit_id: visitId, kind, template_id: templateId || undefined,
      from_date: kind !== 'general' ? fromDate || undefined : undefined,
      to_date: kind === 'sick_leave' ? toDate || undefined : undefined,
      diagnosis: diagnosis.trim() || undefined, addressed_to: addressedTo.trim() || undefined, remarks: remarks.trim() || undefined,
    }),
    onSuccess: onDone,
  })
  const datesOk = kind === 'sick_leave' ? !!fromDate && !!toDate && toDate >= fromDate : kind === 'fitness' ? !!fromDate : true
  return (
    <div className="space-y-2 rounded-lg border border-gray-200 p-3">
      <div className="flex flex-wrap gap-2">
        <select aria-label="Certificate type" value={kind} onChange={e => { setKind(e.target.value as CertificateKind); setTemplateId('') }} className={inputCls}>
          {(['sick_leave', 'fitness', 'general'] as const).map(k => <option key={k} value={k}>{CERTIFICATE_LABELS[k]}</option>)}
        </select>
        <select aria-label="Certificate wording" value={templateId} onChange={e => setTemplateId(e.target.value)} className={inputCls}>
          <option value="">Standard wording</option>
          {templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
      </div>
      {kind !== 'general' && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-1">{kind === 'sick_leave' ? 'Rest from' : 'Fit from'}
            <input aria-label={kind === 'sick_leave' ? 'Rest from' : 'Fit from'} type="date" value={fromDate} onChange={e => setFromDate(e.target.value)} className={inputCls} />
          </label>
          {kind === 'sick_leave' && (
            <label className="flex items-center gap-1">to
              <input aria-label="Rest to" type="date" min={fromDate || undefined} value={toDate} onChange={e => setToDate(e.target.value)} className={inputCls} />
            </label>
          )}
        </div>
      )}
      {kind === 'general' && (
        <input aria-label="Addressed to" placeholder="Addressed to (default: To whom it may concern)" value={addressedTo}
          onChange={e => setAddressedTo(e.target.value)} className={`w-full ${inputCls}`} />
      )}
      <input aria-label="Diagnosis on certificate" placeholder="Diagnosis (optional, printed only if filled)" value={diagnosis}
        onChange={e => setDiagnosis(e.target.value)} className={`w-full ${inputCls}`} />
      <textarea aria-label="Remarks" placeholder="Remarks (optional)" value={remarks} onChange={e => setRemarks(e.target.value)} rows={2} className={`w-full ${inputCls}`} />
      <div className="flex items-center gap-2">
        <button type="button" disabled={!datesOk || issue.isPending} onClick={() => issue.mutate()}
          className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Issue certificate</button>
        <button type="button" onClick={onDone} className="text-xs underline">Close</button>
        {issue.isError && <span role="alert" className="text-xs text-red-700">{detail(issue.error, 'Could not issue the certificate.')}</span>}
      </div>
    </div>
  )
}

function ConsentFormCreator({ visitId, onDone }: { visitId: string; onDone: () => void }) {
  const [procedure, setProcedure] = useState('')
  const [templateId, setTemplateId] = useState('')
  const { data: templates = [] } = useQuery({ queryKey: ['certificate-templates', 'consent'], queryFn: () => certificateService.templates('consent') })
  const create = useMutation({
    mutationFn: () => certificateService.createConsent({ visit_id: visitId, procedure_name: procedure.trim(), template_id: templateId || undefined }),
    onSuccess: onDone,
  })
  return (
    <div className="space-y-2 rounded-lg border border-gray-200 p-3">
      <div className="flex flex-wrap gap-2">
        <input aria-label="Procedure" placeholder="Procedure, e.g. Incision and drainage" value={procedure}
          onChange={e => setProcedure(e.target.value)} className={`min-w-[16rem] flex-1 ${inputCls}`} />
        <select aria-label="Consent wording" value={templateId} onChange={e => setTemplateId(e.target.value)} className={inputCls}>
          <option value="">Standard wording</option>
          {templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
      </div>
      <div className="flex items-center gap-2">
        <button type="button" disabled={procedure.trim().length < 3 || create.isPending} onClick={() => create.mutate()}
          className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Create consent form</button>
        <button type="button" onClick={onDone} className="text-xs underline">Close</button>
        {create.isError && <span role="alert" className="text-xs text-red-700">{detail(create.error, 'Could not create the consent form.')}</span>}
      </div>
    </div>
  )
}

function SignConsent({ form, onDone }: { form: ConsentForm; onDone: () => void }) {
  const [mode, setMode] = useState<'screen' | 'scan'>('screen')
  const [signerName, setSignerName] = useState('')
  const [guardian, setGuardian] = useState(false)
  const [relation, setRelation] = useState('')
  const [witness, setWitness] = useState('')
  const [signature, setSignature] = useState<string | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const signer = { signer_name: signerName.trim(), signer_relation: guardian ? relation.trim() : 'self', witness_name: witness.trim() || undefined }
  const save = useMutation({
    mutationFn: () => mode === 'screen'
      ? certificateService.sign(form.id, { ...signer, signature_png: signature! })
      : certificateService.uploadScan(form.id, file!, signer),
    onSuccess: onDone,
  })
  const ready = signer.signer_name.length >= 2 && (!guardian || relation.trim().length >= 2) && (mode === 'screen' ? !!signature : !!file)
  return (
    <div className="mt-2 space-y-2 rounded-lg border border-gray-200 p-3">
      <div className="flex gap-4 text-sm">
        <label><input type="radio" checked={mode === 'screen'} onChange={() => setMode('screen')} /> Sign on screen</label>
        <label><input type="radio" checked={mode === 'scan'} onChange={() => setMode('scan')} /> Upload signed paper form</label>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <input aria-label="Signer name" placeholder="Name of the person signing" value={signerName} onChange={e => setSignerName(e.target.value)} className={inputCls} />
        <label className="flex items-center gap-1"><input type="checkbox" checked={guardian} onChange={e => setGuardian(e.target.checked)} /> Guardian signs</label>
        {guardian && <input aria-label="Relation to patient" placeholder="Relation, e.g. mother" value={relation} onChange={e => setRelation(e.target.value)} className={inputCls} />}
        <input aria-label="Witness" placeholder="Witness (optional)" value={witness} onChange={e => setWitness(e.target.value)} className={inputCls} />
      </div>
      {mode === 'screen'
        ? <SignaturePad onChange={setSignature} />
        : <input aria-label="Signed form file" type="file" accept="application/pdf,image/jpeg,image/png" onChange={e => setFile(e.target.files?.[0] ?? null)} className="text-sm" />}
      <div className="flex items-center gap-2">
        <button type="button" disabled={!ready || save.isPending} onClick={() => save.mutate()}
          className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Save signature</button>
        <button type="button" onClick={onDone} className="text-xs underline">Close</button>
        {save.isError && <span role="alert" className="text-xs text-red-700">{detail(save.error, 'Could not save the signature.')}</span>}
      </div>
    </div>
  )
}

function certificateSummary(c: MedicalCertificate) {
  if (c.kind === 'sick_leave') return `${CERTIFICATE_LABELS.sick_leave}: ${formatDate(c.from_date)} to ${formatDate(c.to_date)} (${c.days} day${c.days === 1 ? '' : 's'})`
  if (c.kind === 'fitness') return `${CERTIFICATE_LABELS.fitness}: fit from ${formatDate(c.from_date)}`
  return c.addressed_to || CERTIFICATE_LABELS.general
}

/**
 * A-27: medical certificates and procedure consent forms, for one visit (with issue and consent buttons for the
 * visit's doctor) or for the whole patient record. Cancelled ones stay listed and print as cancelled.
 */
export default function CertificatesPanel({ visitId, patientId, canIssue = false, canSign = false, canCancel = false }: {
  visitId?: string; patientId: string; canIssue?: boolean; canSign?: boolean; canCancel?: boolean
}) {
  const qc = useQueryClient()
  const key = visitId ? ['certificates', 'visit', visitId] : ['certificates', 'patient', patientId]
  const { data } = useQuery({ queryKey: key, queryFn: () => visitId ? certificateService.forVisit(visitId) : certificateService.forPatient(patientId) })
  const [open, setOpen] = useState<'certificate' | 'consent' | null>(null)
  const [signing, setSigning] = useState<string | null>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['certificates'] })
  const file = useMutation({
    mutationFn: ({ fetcher, name }: { fetcher: () => Promise<Blob>; name: string }) => fetcher().then(blob => ({ blob, name })),
    onSuccess: ({ blob, name }) => download(blob, name),
  })
  const cancelCert = useMutation({ meta: { failed: 'The certificate was not cancelled.' }, mutationFn: ({ id, reason }: { id: string; reason: string }) => certificateService.cancel(id, reason), onSuccess: refresh })
  const cancelConsent = useMutation({ meta: { failed: 'The consent form was not cancelled.' }, mutationFn: ({ id, reason }: { id: string; reason: string }) => certificateService.cancelConsent(id, reason), onSuccess: refresh })
  const certificates = data?.certificates ?? []
  const consents = data?.consent_forms ?? []

  return (
    <section aria-label="Certificates and consent forms" className="space-y-2">
      <h3 className="text-sm font-semibold text-gray-800">Certificates and consent forms</h3>
      {certificates.length === 0 && consents.length === 0 && <p className="text-xs text-gray-500">None yet.</p>}
      {certificates.length > 0 && (
        <ul className="space-y-1 text-sm">
          {certificates.map(c => (
            <li key={c.id} className={`flex flex-wrap items-center gap-2 ${c.status === 'CANCELLED' ? 'text-gray-500' : ''}`}>
              <span className="font-medium">{c.certificate_number}</span>
              <span className={c.status === 'CANCELLED' ? 'line-through' : ''}>{certificateSummary(c)}</span>
              <StatusBadge status={c.status} />
              {c.status === 'CANCELLED' && c.cancel_reason && <span className="text-xs">({c.cancel_reason})</span>}
              <button type="button" className="text-xs underline"
                onClick={() => file.mutate({ fetcher: () => certificateService.pdf(c.id), name: `${c.certificate_number}.pdf` })}>PDF</button>
              {canCancel && c.status === 'ISSUED' && (
                <CancelWithReason label="Cancel" pending={cancelCert.isPending} onCancel={reason => cancelCert.mutate({ id: c.id, reason })} />
              )}
            </li>
          ))}
        </ul>
      )}
      {consents.length > 0 && (
        <ul className="space-y-1 text-sm">
          {consents.map(f => (
            <li key={f.id} className={f.status === 'CANCELLED' ? 'text-gray-500' : ''}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{f.consent_number}</span>
                <span>Consent: {f.procedure_name}</span>
                <StatusBadge status={f.status} />
                {f.status === 'SIGNED' && f.signer_name && (
                  <span className="text-xs">by {f.signer_name}{f.signer_relation && f.signer_relation !== 'self' ? ` (${f.signer_relation})` : ''}</span>
                )}
                {f.status === 'CANCELLED' && f.cancel_reason && <span className="text-xs">({f.cancel_reason})</span>}
                <button type="button" className="text-xs underline"
                  onClick={() => file.mutate({ fetcher: () => certificateService.consentPdf(f.id), name: `${f.consent_number}.pdf` })}>
                  {f.status === 'PENDING_SIGNATURE' ? 'Print to sign' : 'PDF'}
                </button>
                {f.signed_via === 'scan' && (
                  <button type="button" className="text-xs underline"
                    onClick={() => file.mutate({ fetcher: () => certificateService.signedFile(f.id), name: `${f.consent_number}-signed` })}>Signed scan</button>
                )}
                {canSign && f.status === 'PENDING_SIGNATURE' && signing !== f.id && (
                  <button type="button" className="text-xs text-primary underline" onClick={() => setSigning(f.id)}>Record signature</button>
                )}
                {canCancel && f.status !== 'CANCELLED' && (
                  <CancelWithReason label={f.status === 'SIGNED' ? 'Withdraw' : 'Cancel'} pending={cancelConsent.isPending}
                    onCancel={reason => cancelConsent.mutate({ id: f.id, reason })} />
                )}
              </div>
              {signing === f.id && <SignConsent form={f} onDone={() => { setSigning(null); refresh() }} />}
            </li>
          ))}
        </ul>
      )}
      {file.isError && <p role="alert" className="text-xs text-red-700">{detail(file.error, 'Could not download the file.')}</p>}
      {canIssue && visitId && (
        open === 'certificate' ? <IssueCertificateForm visitId={visitId} onDone={() => { setOpen(null); refresh() }} />
        : open === 'consent' ? <ConsentFormCreator visitId={visitId} onDone={() => { setOpen(null); refresh() }} />
        : (
          <div className="flex gap-2">
            <button type="button" onClick={() => setOpen('certificate')} className="rounded-lg border border-primary px-3 py-1.5 text-sm font-medium text-primary">Medical certificate</button>
            <button type="button" onClick={() => setOpen('consent')} className="rounded-lg border border-primary px-3 py-1.5 text-sm font-medium text-primary">Consent form</button>
          </div>
        )
      )}
    </section>
  )
}
