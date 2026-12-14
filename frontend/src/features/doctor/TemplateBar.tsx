/**
 * A-28: pick one of the doctor's templates (own, department or hospital-wide) to insert, or save the current
 * form as a new personal template.
 */
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { templateService, type ClinicalTemplate, type TemplateKind } from '@/services/templateService'

const KIND_LABEL: Record<TemplateKind, string> = {
  consultation: 'Template', diagnosis: 'Favourite diagnosis', rx_set: 'Rx set', order_set: 'Order set',
}

export default function TemplateBar({
  kinds,
  label,
  onInsert,
  saveKind,
  saveLabel,
  buildContent,
}: {
  kinds: TemplateKind[]
  label: string
  onInsert: (template: ClinicalTemplate) => Promise<string | void> | string | void
  saveKind?: TemplateKind
  saveLabel?: string
  /** Content of the current form for ``saveKind``, or a message why it cannot be saved yet. */
  buildContent?: () => Record<string, unknown> | string
}) {
  const qc = useQueryClient()
  const [selected, setSelected] = useState('')
  const [naming, setNaming] = useState(false)
  const [name, setName] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const { data: templates = [] } = useQuery({
    queryKey: ['clinical-templates'],
    queryFn: () => templateService.list(),
    staleTime: 60_000,
  })
  const options = templates.filter(t => kinds.includes(t.kind))

  const insert = async () => {
    const template = options.find(t => t.id === selected)
    if (!template) return
    try {
      const note = await onInsert(template)
      setMessage(note || `Inserted “${template.name}”.`)
    } catch {
      setMessage('Could not insert this template. Try again.')
    }
  }

  const save = async () => {
    if (!saveKind || !buildContent || !name.trim()) return
    const content = buildContent()
    if (typeof content === 'string') {
      setMessage(content)
      return
    }
    try {
      await templateService.create({ kind: saveKind, name: name.trim(), content })
      qc.invalidateQueries({ queryKey: ['clinical-templates'] })
      setMessage(`Saved “${name.trim()}”.`)
      setNaming(false)
      setName('')
    } catch {
      setMessage('Could not save the template.')
    }
  }

  return (
    <div className="rounded-lg border border-gray-200 bg-gray-50 px-3 py-2 text-sm space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-gray-700">{label}</span>
        <select aria-label={label} value={selected} onChange={e => setSelected(e.target.value)}
          className="rounded border border-gray-300 px-2 py-1 text-sm">
          <option value="">{options.length ? 'Choose…' : 'None saved yet'}</option>
          {options.map(t => (
            <option key={t.id} value={t.id}>
              {t.name} — {KIND_LABEL[t.kind]}{t.scope !== 'own' ? ` (${t.scope})` : ''}
            </option>
          ))}
        </select>
        <button type="button" disabled={!selected} onClick={insert}
          className="rounded bg-primary px-3 py-1 text-white disabled:opacity-50">Insert</button>
        {saveKind && !naming && (
          <button type="button" onClick={() => { setNaming(true); setMessage(null) }}
            className="text-primary hover:underline">{saveLabel}</button>
        )}
        {naming && (
          <>
            <input aria-label="Template name" value={name} onChange={e => setName(e.target.value)}
              placeholder="Name" className="rounded border border-gray-300 px-2 py-1" />
            <button type="button" disabled={!name.trim()} onClick={save}
              className="rounded bg-gray-800 px-3 py-1 text-white disabled:opacity-50">Save</button>
            <button type="button" onClick={() => setNaming(false)} className="text-gray-500">Cancel</button>
          </>
        )}
      </div>
      {message && <p role="status" className="text-xs text-gray-600">{message}</p>}
    </div>
  )
}
