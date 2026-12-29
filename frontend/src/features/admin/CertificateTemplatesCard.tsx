/**
 * A-27: the hospital's wording for medical certificates and procedure consent forms. Doctors pick one when they
 * issue; placeholders such as {patient_name} are filled in then. Issued certificates keep the wording they were
 * issued with, so editing or retiring a template never changes them.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CERTIFICATE_LABELS, certificateService, type CertificateTemplate, type TemplateKind } from '@/services/certificateService'

const KINDS: TemplateKind[] = ['sick_leave', 'fitness', 'general', 'consent']
const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'

function detail(err: unknown) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : 'Could not save the template.'
}

export default function CertificateTemplatesCard() {
  const qc = useQueryClient()
  const { data: templates = [] } = useQuery({ queryKey: ['certificate-templates', 'admin'], queryFn: () => certificateService.templates(undefined, true) })
  const { data: placeholders } = useQuery({ queryKey: ['certificate-placeholders'], queryFn: certificateService.placeholders, staleTime: Infinity })
  const [editing, setEditing] = useState<CertificateTemplate | 'new' | null>(null)
  const [kind, setKind] = useState<TemplateKind>('sick_leave')
  const [name, setName] = useState('')
  const [body, setBody] = useState('')
  const refresh = () => qc.invalidateQueries({ queryKey: ['certificate-templates'] })
  const save = useMutation({
    mutationFn: () => editing === 'new'
      ? certificateService.createTemplate({ kind, name: name.trim(), body })
      : certificateService.updateTemplate((editing as CertificateTemplate).id, { name: name.trim(), body }),
    onSuccess: () => { setEditing(null); refresh() },
  })
  const toggle = useMutation({
    meta: { failed: 'The template was not changed.' },
    mutationFn: (t: CertificateTemplate) => certificateService.updateTemplate(t.id, { is_active: !t.is_active }),
    onSuccess: refresh,
  })
  const start = (t: CertificateTemplate | 'new') => {
    setEditing(t)
    if (t === 'new') { setKind('sick_leave'); setName(''); setBody(placeholders?.sick_leave.default_body ?? '') }
    else { setKind(t.kind); setName(t.name); setBody(t.body) }
  }

  return (
    <section aria-label="Certificate and consent templates" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold text-gray-900">Certificate and consent templates</h2>
        {!editing && <button type="button" onClick={() => start('new')} className="text-primary hover:underline text-sm">Add template</button>}
      </div>
      {templates.length === 0 && <p className="text-gray-600">No templates yet; doctors get the standard wording.</p>}
      <ul className="space-y-1">
        {templates.map(t => (
          <li key={t.id} className={`flex flex-wrap items-center gap-2 ${t.is_active ? '' : 'text-gray-400'}`}>
            <span className="font-medium">{t.name}</span>
            <span className="text-xs text-gray-500">{CERTIFICATE_LABELS[t.kind]}{t.is_active ? '' : ', retired'}</span>
            <button type="button" className="text-xs underline" onClick={() => start(t)}>Edit</button>
            <button type="button" className="text-xs underline" onClick={() => toggle.mutate(t)}>{t.is_active ? 'Retire' : 'Restore'}</button>
          </li>
        ))}
      </ul>
      {editing && (
        <div className="space-y-2 rounded-lg border border-gray-200 p-3">
          <div className="flex flex-wrap gap-2">
            <select aria-label="Template type" value={kind} disabled={editing !== 'new'}
              onChange={e => { const k = e.target.value as TemplateKind; setKind(k); if (!body.trim() || body === placeholders?.[kind]?.default_body) setBody(placeholders?.[k]?.default_body ?? '') }}
              className={inputCls}>
              {KINDS.map(k => <option key={k} value={k}>{CERTIFICATE_LABELS[k]}</option>)}
            </select>
            <input aria-label="Template name" placeholder="Name" value={name} onChange={e => setName(e.target.value)} className={`flex-1 ${inputCls}`} />
          </div>
          <textarea aria-label="Template wording" value={body} onChange={e => setBody(e.target.value)} rows={5} className={`w-full ${inputCls}`} />
          {placeholders && (
            <p className="text-xs text-gray-500">
              Placeholders: {placeholders[kind].placeholders.map(p => `{${p}}`).join(' ')}
            </p>
          )}
          <div className="flex items-center gap-2">
            <button type="button" disabled={name.trim().length < 2 || body.trim().length < 20 || save.isPending} onClick={() => save.mutate()}
              className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Save template</button>
            <button type="button" onClick={() => setEditing(null)} className="text-xs underline">Cancel</button>
            {save.isError && <span role="alert" className="text-xs text-red-700">{detail(save.error)}</span>}
          </div>
        </div>
      )}
    </section>
  )
}
