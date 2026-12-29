import { useMemo, useState } from 'react'
import PatientMessagesCard from './PatientMessagesCard'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  missingVariables, notificationTemplateService, refLabel, templateRefError,
  type MessagingProvider, type NotificationTemplate, type TemplateChannel,
} from '@/services/notificationTemplateService'
import ListTable from '@/components/shared/ListTable'

/** A-05b: hospital admins register each message template per vendor (MSG91, Twilio) and channel. */

const PROVIDERS: [MessagingProvider, string][] = [['msg91', 'MSG91'], ['twilio', 'Twilio']]
const CHANNELS: [TemplateChannel, string][] = [['whatsapp', 'WhatsApp'], ['sms', 'SMS']]

interface Draft {
  id: string | null
  template_key: string
  channel: TemplateChannel
  provider: MessagingProvider
  language: string
  provider_template_ref: string
  dlt_template_id: string
  variables: string
  buttons: string
  has_document: boolean
}

const EMPTY: Draft = {
  id: null, template_key: '', channel: 'whatsapp', provider: 'msg91', language: 'en', provider_template_ref: '',
  dlt_template_id: '', variables: '', buttons: '', has_document: false,
}

const splitList = (value: string) => value.split(',').map(item => item.trim()).filter(Boolean)
const apiError = (error: unknown, fallback: string) => {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg).replace(/^Value error, /, '')
  return fallback
}

export default function NotificationTemplatesPage() {
  const qc = useQueryClient()
  const [draft, setDraft] = useState<Draft | null>(null)
  const [message, setMessage] = useState('')
  const templates = useQuery({ queryKey: ['notification-templates'], queryFn: notificationTemplateService.list })
  const keys = useQuery({ queryKey: ['notification-template-keys'], queryFn: notificationTemplateService.keys })
  const keyInfo = useMemo(() => keys.data?.find(k => k.template_key === draft?.template_key), [keys.data, draft?.template_key])

  const done = (text: string) => {
    qc.invalidateQueries({ queryKey: ['notification-templates'] })
    setDraft(null)
    setMessage(text)
  }
  const save = useMutation({
    mutationFn: (d: Draft) => {
      const body = {
        language: d.language.trim() || 'en', provider: d.provider, provider_template_ref: d.provider_template_ref.trim(),
        dlt_template_id: d.channel === 'sms' && d.dlt_template_id.trim() ? d.dlt_template_id.trim() : null,
        variables: splitList(d.variables), buttons: d.channel === 'whatsapp' ? splitList(d.buttons) : [],
        has_document: d.channel === 'whatsapp' && d.has_document, is_active: true,
      }
      return d.id
        ? notificationTemplateService.update(d.id, body)
        : notificationTemplateService.create({ ...body, template_key: d.template_key, channel: d.channel })
    },
    onSuccess: () => done('Template saved'),
  })
  const toggle = useMutation({
    meta: { failed: 'The template was not changed.' },
    mutationFn: (t: NotificationTemplate) => notificationTemplateService.update(t.id, { is_active: !t.is_active }),
    onSuccess: (t) => done(t.is_active ? 'Template reactivated' : 'Template deactivated'),
  })

  const startNew = () => { setMessage(''); save.reset(); setDraft({ ...EMPTY }) }
  const startEdit = (t: NotificationTemplate) => {
    setMessage(''); save.reset()
    setDraft({
      id: t.id, template_key: t.template_key, channel: t.channel, provider: t.provider, language: t.language,
      provider_template_ref: t.provider_template_ref, dlt_template_id: t.dlt_template_id ?? '',
      variables: t.variables.join(', '), buttons: t.buttons.join(', '), has_document: t.has_document,
    })
  }
  const chooseKey = (key: string) => {
    const info = keys.data?.find(k => k.template_key === key)
    setDraft(d => d && {
      ...d, template_key: key, variables: (info?.variables ?? []).join(', '),
      channel: info && !info.channels.includes(d.channel) ? info.channels[0] : d.channel,
    })
  }

  const refProblem = draft ? templateRefError(draft.provider, draft.provider_template_ref) : null
  const missing = draft ? missingVariables(keyInfo, splitList(draft.variables)) : []

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-gray-900">Message Templates</h1>
          <p className="text-sm text-gray-500 mt-1">Register the approved template of your messaging vendor for each message HMS sends. The vendor per channel is chosen under Integrations.</p>
        </div>
        <button type="button" onClick={startNew} className="bg-primary text-white rounded-lg px-3 py-2 text-sm font-medium">Add template</button>
      </div>
      {message && <p role="status" className="text-sm text-green-700 bg-green-50 rounded-lg px-3 py-2">{message}</p>}

      {draft && (
        <section aria-label="Template form" className="bg-white border border-gray-200 rounded-xl p-5 space-y-4">
          <h2 className="font-semibold text-gray-900">{draft.id ? 'Edit template' : 'New template'}</h2>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <label className="text-xs text-gray-600">Message
              <select aria-label="Message" value={draft.template_key} disabled={!!draft.id} onChange={e => chooseKey(e.target.value)} className="block w-full border rounded px-2 py-1.5 text-sm">
                <option value="">Select…</option>
                {keys.data?.map(k => <option key={k.template_key} value={k.template_key}>{k.template_key} — {k.description}</option>)}
              </select>
            </label>
            <label className="text-xs text-gray-600">Channel
              <select aria-label="Channel" value={draft.channel} disabled={!!draft.id} onChange={e => setDraft({ ...draft, channel: e.target.value as TemplateChannel })} className="block w-full border rounded px-2 py-1.5 text-sm">
                {CHANNELS.filter(([value]) => !keyInfo || keyInfo.channels.includes(value)).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="text-xs text-gray-600">Vendor
              <select aria-label="Vendor" value={draft.provider} onChange={e => setDraft({ ...draft, provider: e.target.value as MessagingProvider })} className="block w-full border rounded px-2 py-1.5 text-sm">
                {PROVIDERS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="text-xs text-gray-600">Language
              <input aria-label="Language" value={draft.language} onChange={e => setDraft({ ...draft, language: e.target.value })} className="block w-full border rounded px-2 py-1.5 text-sm" />
            </label>
          </div>
          <label className="block text-xs text-gray-600">{refLabel(draft.provider, draft.channel)}
            <input aria-label="Template reference" value={draft.provider_template_ref} onChange={e => setDraft({ ...draft, provider_template_ref: e.target.value })} className="block w-full border rounded px-2 py-1.5 text-sm" />
          </label>
          <label className="block text-xs text-gray-600">Variables, in the order the vendor template uses them (comma separated)
            <input aria-label="Variables" value={draft.variables} onChange={e => setDraft({ ...draft, variables: e.target.value })} className="block w-full border rounded px-2 py-1.5 text-sm" />
          </label>
          {keyInfo && <p className="text-xs text-gray-500">This message provides: {keyInfo.variables.join(', ')}</p>}
          {missing.length > 0 && <p className="text-xs text-amber-700">Not used by this template: {missing.join(', ')}</p>}
          {draft.channel === 'sms' && (
            <label className="block text-xs text-gray-600">DLT template ID (optional, India)
              <input aria-label="DLT template ID" value={draft.dlt_template_id} onChange={e => setDraft({ ...draft, dlt_template_id: e.target.value })} className="block w-full border rounded px-2 py-1.5 text-sm" />
            </label>
          )}
          {draft.channel === 'whatsapp' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <label className="text-xs text-gray-600">Quick-reply button codes (MSG91, comma separated)
                <input aria-label="Buttons" value={draft.buttons} onChange={e => setDraft({ ...draft, buttons: e.target.value })} className="block w-full border rounded px-2 py-1.5 text-sm" />
              </label>
              <label className="flex items-center gap-2 text-xs text-gray-600 mt-5">
                <input type="checkbox" checked={draft.has_document} onChange={e => setDraft({ ...draft, has_document: e.target.checked })} />
                Has a document header (prescription PDF)
              </label>
            </div>
          )}
          {refProblem && draft.provider_template_ref && <p className="text-xs text-red-600">{refProblem}</p>}
          {save.isError && <p role="alert" className="text-sm text-red-600">{apiError(save.error, 'Could not save the template')}</p>}
          <div className="flex gap-2 justify-end">
            <button type="button" onClick={() => setDraft(null)} className="border border-gray-300 rounded px-3 py-2 text-sm">Cancel</button>
            <button type="button" disabled={save.isPending || !draft.template_key || !!refProblem} onClick={() => save.mutate(draft)} className="bg-primary text-white rounded px-3 py-2 text-sm disabled:opacity-50">Save template</button>
          </div>
        </section>
      )}

      <PatientMessagesCard />

      <section className="bg-white border border-gray-200 rounded-xl overflow-hidden">
        {templates.isLoading ? <p role="status" className="p-5 text-sm text-gray-400">Loading templates…</p>
          : templates.isError ? <p role="alert" className="p-5 text-sm text-red-600">Could not load the templates.</p>
          : !templates.data?.length ? <p className="p-5 text-sm text-gray-500">No templates registered yet. Messages are not sent until a template exists for the vendor of each channel.</p>
          : (
            <ListTable actions className="w-full text-sm">
              <thead className="bg-gray-50 text-xs text-gray-500 text-left">
                <tr><th className="px-4 py-2">Message</th><th className="px-4 py-2">Channel</th><th className="px-4 py-2">Vendor</th><th className="px-4 py-2">Template</th><th className="px-4 py-2">Variables</th><th className="px-4 py-2">Status</th><th className="px-4 py-2" /></tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {templates.data.map(t => (
                  <tr key={t.id} className={t.is_active ? '' : 'text-gray-400'}>
                    <td className="px-4 py-2">{t.template_key} <span className="text-xs text-gray-400">{t.language}</span></td>
                    <td className="px-4 py-2">{t.channel === 'sms' ? 'SMS' : 'WhatsApp'}</td>
                    <td className="px-4 py-2">{t.provider === 'twilio' ? 'Twilio' : 'MSG91'}</td>
                    <td className="px-4 py-2 font-mono text-xs">{t.provider_template_ref}</td>
                    <td className="px-4 py-2 text-xs">{t.variables.join(', ')}</td>
                    <td className="px-4 py-2">{t.is_active ? 'Active' : 'Inactive'}</td>
                    <td className="px-4 py-2 text-right whitespace-nowrap">
                      <button type="button" onClick={() => startEdit(t)} className="text-primary text-xs mr-3">Edit</button>
                      <button type="button" onClick={() => toggle.mutate(t)} disabled={toggle.isPending} className="text-xs text-gray-600">{t.is_active ? 'Deactivate' : 'Reactivate'}</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </ListTable>
          )}
      </section>
    </div>
  )
}
