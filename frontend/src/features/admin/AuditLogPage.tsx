/**
 * HMS-R046: who changed what, for the hospital admin and an auditor. Read only. The server records each search, so the
 * list is asked for on Search and not while typing, and never refreshes by itself.
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import LoadMore from '@/components/shared/LoadMore'
import PageHeader from '@/components/shared/PageHeader'
import { useWorklist } from '@/hooks/useWorklist'
import { localDay } from '@/lib/localDay'
import { roleNames } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { auditLogService, type AuditEntry, type AuditFilters } from '@/services/auditLogService'

const FIELD = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const DAY = 24 * 60 * 60 * 1000

/** "cashier_shift" and "SupplierReturn" as words. */
const words = (name: string) => {
  const text = name.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_.]+/g, ' ').toLowerCase()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

const shown = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return 'empty'
  if (typeof value === 'boolean') return value ? 'yes' : 'no'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function Changes({ entry }: { entry: AuditEntry }) {
  if (entry.contents_hidden) {
    return (
      <span className="text-gray-600">
        {entry.changes.length > 0 && <>{entry.changes.map(c => words(c.field)).join(', ')}. </>}
        Contents are not shown to an auditor.
      </span>
    )
  }
  if (entry.changes.length === 0) return <span className="text-gray-600">No values recorded</span>
  const list = (
    <ul className="space-y-0.5">
      {entry.changes.map(c => (
        <li key={c.field} className="[overflow-wrap:anywhere]">
          <span className="font-medium">{words(c.field)}:</span>{' '}
          {c.before === null || c.before === undefined ? shown(c.after) : <>{shown(c.before)} <span className="text-gray-600">changed to</span> {shown(c.after)}</>}
        </li>
      ))}
    </ul>
  )
  return entry.changes.length <= 4 ? list : (
    <details><summary className="cursor-pointer text-primary">{entry.changes.length} fields</summary>{list}</details>
  )
}

export default function AuditLogPage() {
  const [form, setForm] = useState(() => ({
    date_from: localDay(new Date(Date.now() - 6 * DAY)), date_to: localDay(), user_id: '', uhid: '', action: '', resource_type: '',
  }))
  const [search, setSearch] = useState({ filters: form, count: 0 })
  const options = useQuery({ queryKey: ['audit-log-options'], queryFn: auditLogService.options })
  const list = useWorklist<AuditEntry>(['audit-log', search], paging => {
    const { date_from, date_to, ...optional } = search.filters
    const chosen = Object.fromEntries(Object.entries(optional).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v))
    return auditLogService.search({ date_from, date_to, ...chosen, ...paging } as AuditFilters & typeof paging)
  }, { staleTime: Infinity })

  const field = (name: keyof typeof form) => ({
    value: form[name], className: FIELD,
    onChange: (e: { target: { value: string } }) => setForm(f => ({ ...f, [name]: e.target.value })),
  })
  // A wrong UHID or range is the reader's to correct; anything else is a failed load, which ListState offers to repeat.
  const status = (list.error as { response?: { status?: number } } | null)?.response?.status
  const refused = status === 404 || status === 422

  return (
    <div className="max-w-6xl space-y-5 p-6">
      <PageHeader title="Audit log" note="Who changed what, newest first. Each search here is recorded too." />

      <form onSubmit={e => { e.preventDefault(); setSearch(s => ({ filters: form, count: s.count + 1 })) }}
        className="grid gap-3 rounded-lg border border-gray-200 bg-white p-4 sm:grid-cols-2 lg:grid-cols-3">
        <FormField label="From"><input type="date" required max={form.date_to} {...field('date_from')} /></FormField>
        <FormField label="To"><input type="date" required min={form.date_from} {...field('date_to')} /></FormField>
        <FormField label="Patient UHID"><input type="text" maxLength={20} autoComplete="off" placeholder="The whole UHID" {...field('uhid')} /></FormField>
        <FormField label="Done by">
          <select {...field('user_id')}>
            <option value="">Anyone</option>
            {options.data?.people.map(p => <option key={p.id} value={p.id}>{p.name} ({roleNames([p.role])})</option>)}
          </select>
        </FormField>
        <FormField label="Action">
          <select {...field('action')}>
            <option value="">Any action</option>
            {options.data?.actions.map(a => <option key={a} value={a}>{words(a)}</option>)}
          </select>
        </FormField>
        <FormField label="Record">
          <select {...field('resource_type')}>
            <option value="">Any record</option>
            {options.data?.resource_types.map(t => <option key={t} value={t}>{words(t)}</option>)}
          </select>
        </FormField>
        <div className="flex flex-wrap items-center gap-3 sm:col-span-2 lg:col-span-3">
          <button type="submit" className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white hover:bg-primary/90">Search</button>
          {options.isError && (
            <p role="alert" className="text-sm text-red-700">
              The choices could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void options.refetch() }}>Try again</button>
            </p>
          )}
        </div>
      </form>

      {refused ? (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {serverMessage(list.error, 'Check the dates and the UHID.')}
        </p>
      ) : (
        <ListState list={list} isEmpty={list.items.length === 0} what="The audit log"
          empty={<p className="rounded-lg border border-gray-200 bg-white px-4 py-6 text-center text-sm text-gray-600">Nothing was recorded for this search.</p>}>
          <div className="rounded-lg border border-gray-200 bg-white">
            <ListTable aria-label="Audit log" className="w-full text-sm">
              <thead className="bg-gray-50 text-left text-gray-600">
                <tr>{['When', 'Who', 'What', 'Patient', 'Details'].map(h => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody>
                {list.items.map(entry => (
                  <tr key={entry.id} className="border-t align-top">
                    <td className="px-4 py-2 lg:whitespace-nowrap">{new Date(entry.at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'medium' })}</td>
                    <td className="px-4 py-2">
                      {entry.user_name ?? 'HMS itself'}
                      {entry.role && <div className="text-xs text-gray-600">{roleNames([entry.role])}</div>}
                      {entry.source_ip && <div className="text-xs text-gray-600">from {entry.source_ip}</div>}
                    </td>
                    <td className="px-4 py-2">
                      {words(entry.action)}
                      <div className="text-xs text-gray-600">{words(entry.resource_type)}</div>
                    </td>
                    <td className="px-4 py-2">{entry.patient_uhid ?? 'None'}</td>
                    <td className="px-4 py-2">
                      <Changes entry={entry} />
                      {entry.reason && <p className="mt-1 [overflow-wrap:anywhere]"><span className="font-medium">Reason:</span> {entry.reason}</p>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </ListTable>
          </div>
          <LoadMore list={list} label="Show older entries" />
        </ListState>
      )}
    </div>
  )
}
