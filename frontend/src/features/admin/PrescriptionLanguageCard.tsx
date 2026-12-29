/**
 * A-51: the hospital's second language for printed prescription instructions, and the hospital's own wording
 * in that language (no machine translation). Anything left blank prints in English only.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { translationService, type TranslationKind } from '@/services/translationService'
import ListTable from '@/components/shared/ListTable'

const KIND_LABELS: Record<TranslationKind, string> = {
  frequency: 'Frequency', timing: 'Timing', route: 'Route', label: 'Words and heading', medicine: 'Medicines',
}
const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'

function detail(err: unknown) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : 'Could not save.'
}

export default function PrescriptionLanguageCard() {
  const qc = useQueryClient()
  const { data: settings } = useQuery({ queryKey: ['language-settings'], queryFn: translationService.settings })
  const language = settings?.second_language ?? null
  const { data: catalogue } = useQuery({
    queryKey: ['translations', language], queryFn: translationService.catalogue, enabled: !!language,
  })
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [medicine, setMedicine] = useState({ name: '', text: '' })
  const refresh = () => qc.invalidateQueries({ queryKey: ['translations'] })

  const setLanguage = useMutation({
    mutationFn: (code: string | null) => translationService.setSecondLanguage(code),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['language-settings'] }),
  })
  const save = useMutation({
    mutationFn: (v: { kind: TranslationKind; source_key: string; text: string }) =>
      translationService.upsert({ language: language!, ...v }),
    onSuccess: (_, v) => {
      setDrafts(d => { const next = { ...d }; delete next[`${v.kind}:${v.source_key}`]; return next })
      if (v.kind === 'medicine') setMedicine({ name: '', text: '' })
      refresh()
    },
  })
  const remove = useMutation({ mutationFn: translationService.remove, onSuccess: refresh })
  const error = setLanguage.error ?? save.error ?? remove.error

  const saved = new Map((catalogue?.translations ?? []).map(t => [`${t.kind}:${t.source_key}`, t]))
  const kinds = (['frequency', 'timing', 'route', 'label'] as TranslationKind[])
  const medicines = (catalogue?.translations ?? []).filter(t => t.kind === 'medicine')

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-5 space-y-4">
      <div>
        <h2 className="font-semibold text-gray-900">Prescription language</h2>
        <p className="text-sm text-gray-600">Record which patients want instructions in this language and enter
          your own wording. Prescriptions still print in English for now; the wording is saved with each prescription
          for when printing in this language is switched on.</p>
      </div>
      {error && <div role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{detail(error)}</div>}
      <label className="block text-sm text-gray-700">Second language
        <select aria-label="Second language" value={language ?? ''} disabled={setLanguage.isPending}
          onChange={e => setLanguage.mutate(e.target.value || null)} className={`${inputCls} ml-2`}>
          <option value="">None (English only)</option>
          {settings?.supported.map(l => <option key={l.code} value={l.code}>{l.name} — {l.native_name}</option>)}
        </select>
      </label>

      {language && catalogue && (
        <div className="space-y-4">
          {kinds.map(kind => (
            <div key={kind}>
              <h3 className="text-sm font-medium text-gray-800">{KIND_LABELS[kind]}
                {catalogue.missing[kind]?.length ? <span className="ml-2 text-xs text-amber-700">{catalogue.missing[kind]!.length} not translated</span> : null}
              </h3>
              <ListTable cards={false} className="w-full text-sm">
                <tbody>
                  {catalogue.standard_keys.filter(k => k.kind === kind).map(k => {
                    const id = `${k.kind}:${k.source_key}`
                    const value = drafts[id] ?? saved.get(id)?.text ?? ''
                    return (
                      <tr key={id}>
                        <td className="py-1 pr-2 text-gray-600 w-1/2">{k.description}</td>
                        <td className="py-1"><input aria-label={`Translation for ${k.description}`} value={value}
                          onChange={e => setDrafts(d => ({ ...d, [id]: e.target.value }))} className={`${inputCls} w-full`} /></td>
                        <td className="py-1 pl-2 w-16">
                          {drafts[id] !== undefined && drafts[id].trim() && (
                            <button type="button" onClick={() => save.mutate({ kind: k.kind, source_key: k.source_key, text: drafts[id] })}
                              className="text-primary text-sm">Save</button>)}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </ListTable>
            </div>
          ))}
          <div>
            <h3 className="text-sm font-medium text-gray-800">{KIND_LABELS.medicine}</h3>
            <p className="text-xs text-gray-500">Optional: the medicine name as patients should read it. Match the name as prescribed.</p>
            <ul className="text-sm">
              {medicines.map(m => (
                <li key={m.id} className="flex items-center gap-2 py-0.5">
                  <span className="text-gray-600">{m.source_key}</span><span>→ {m.text}</span>
                  <button type="button" onClick={() => remove.mutate(m.id)} className="text-xs text-red-600">Remove</button>
                </li>
              ))}
            </ul>
            <div className="flex gap-2 mt-1">
              <input aria-label="Medicine name (English)" placeholder="Medicine as prescribed" value={medicine.name}
                onChange={e => setMedicine(m => ({ ...m, name: e.target.value }))} className={inputCls} />
              <input aria-label="Medicine name (translation)" placeholder="Translation" value={medicine.text}
                onChange={e => setMedicine(m => ({ ...m, text: e.target.value }))} className={inputCls} />
              <button type="button" disabled={!medicine.name.trim() || !medicine.text.trim()}
                onClick={() => save.mutate({ kind: 'medicine', source_key: medicine.name, text: medicine.text })}
                className="rounded bg-primary px-3 py-1 text-sm text-white disabled:opacity-50">Add</button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
