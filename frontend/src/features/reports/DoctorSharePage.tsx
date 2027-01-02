/** A-32 (HMS-R053): what consultants get of the fees, month by month. A doctor sees only their own statement. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import Dialog from '@/components/shared/Dialog'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import PageHeader from '@/components/shared/PageHeader'
import { rupees } from '@/features/billing/money'
import { localDay } from '@/lib/localDay'
import { useHasRole } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { doctorShareService, type DoctorTerms, type PartKind, type ProcedurePart, type ProcedureShares, type ShareLine, type ShareStatement, type ShareTerms } from '@/services/doctorShareService'

const FIELD = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const LINK = 'text-sm font-medium text-primary hover:underline'
const PLAIN = 'rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50'
const BOX = 'rounded-xl border border-gray-200 bg-white'
const KEY = 'doctor-share'
const AMOUNTS = ['consultation', 'fixed', 'procedure', 'package', 'share'] as const

const COLUMNS = ['Doctor', 'Consultations', 'Full fees', 'Share of fees', 'To reach the fixed amount', 'Procedures', 'Packages', 'Total share']

const dayText = (day: string) => new Date(`${day}T00:00:00`).toLocaleDateString('en-IN')
const monthText = (month: string) => new Date(`${month}T00:00:00`).toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })
const monthAgo = (n: number) => { const now = new Date(); return localDay(new Date(now.getFullYear(), now.getMonth() - n, 1)) }
const MONTHS = () => Array.from({ length: 24 }, (_, i) => monthAgo(i))

/** A name that starts like a formula must stay text in a spreadsheet. */
const cell = (value: string) => `"${(/^[=+@\t\r-]/.test(value) && Number.isNaN(Number(value)) ? `'${value}` : value).replace(/"/g, '""')}"`
function download(name: string, rows: string[][]) {
  const url = URL.createObjectURL(new Blob(['\ufeff', rows.map(r => r.map(cell).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' }))
  Object.assign(document.createElement('a'), { href: url, download: name }).click()
  URL.revokeObjectURL(url)
}

const HEAD = 'bg-gray-50 text-left text-xs text-gray-600'
const Head = ({ names, from }: { names: string[]; from: number }) => (
  <thead className={HEAD}><tr>{names.map((h, i) => <th key={h} className={`px-4 py-2 font-medium ${i >= from ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
)
const money = 'whitespace-nowrap px-4 py-3 text-right tabular-nums'

function Lines({ lines }: { lines: ShareLine[] }) {
  return (
    <div className={BOX}>
      <ListTable className="w-full text-sm">
        <Head names={['Visit', 'UHID', 'Charge', 'Full fee', 'Share']} from={3} />
        <tbody className="divide-y divide-gray-100">
          {lines.map((l, i) => (
            <tr key={i}>
              <td className="whitespace-nowrap px-4 py-3">{l.kind === 'fixed' ? 'Whole month' : dayText(l.day)}</td>
              <td className="px-4 py-3">{l.uhid ?? 'None'}</td>
              <td className="px-4 py-3 [overflow-wrap:anywhere]">{l.description}</td>
              <td className={money}>{l.kind === 'package' ? 'In the package' : l.kind === 'fixed' ? 'None' : rupees(l.fee)}</td>
              <td className={`${money} ${Number(l.share) < 0 ? 'text-red-700' : ''}`}>{rupees(l.share)}</td>
            </tr>
          ))}
        </tbody>
      </ListTable>
    </div>
  )
}

const State = ({ of }: { of: ShareStatement }) => (
  <p className="text-sm text-gray-900">
    Share of {monthText(of.month)}: <strong>{rupees(of.total)}</strong>, before tax.{' '}
    {of.closed_at ? `Closed on ${new Date(of.closed_at).toLocaleDateString('en-IN')}. Later payments and refunds are in the next month.` : 'Not closed yet: the amounts can still change.'}
  </p>
)
const NOTHING = <p className={`${BOX} p-8 text-center text-sm text-gray-600`}>No share in this month.</p>

function Mine({ month }: { month: string }) {
  const list = useQuery({ queryKey: [KEY, 'mine', month], queryFn: () => doctorShareService.mine(month) })
  return <ListState list={list} isEmpty={!list.data?.lines.length} empty={NOTHING}>{list.data && <><State of={list.data} /><Lines lines={list.data.lines} /></>}</ListState>
}

function Charges({ month, doctor, onBack }: { month: string; doctor: { doctor_id: string; doctor_name: string }; onBack: () => void }) {
  const list = useQuery({ queryKey: [KEY, 'statement', month, doctor.doctor_id], queryFn: () => doctorShareService.statement(month, doctor.doctor_id) })
  return (
    <section aria-label={doctor.doctor_name} className="space-y-4">
      <button type="button" onClick={onBack} className={LINK}>Back to all doctors</button>
      <h2 className="text-lg font-semibold text-gray-900">{doctor.doctor_name}</h2>
      <ListState list={list} isEmpty={!list.data?.lines.length} empty={NOTHING}>
        {list.data && <>
          <State of={list.data} />
          <button type="button" className={PLAIN} onClick={() => download(`doctor-share-${month.slice(0, 7)}-${doctor.doctor_name.replace(/\W+/g, '-')}.csv`, [
            ['Visit', 'UHID', 'Charge', 'Full fee', 'Share'], ...list.data.lines.map(l => [l.day, l.uhid ?? '', l.description, l.fee, l.share])])}>Download</button>
          <Lines lines={list.data.lines} />
        </>}
      </ListState>
    </section>
  )
}

function Statement({ month }: { month: string }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState<{ doctor_id: string; doctor_name: string } | null>(null)
  const [closing, setClosing] = useState(false)
  const list = useQuery({ queryKey: [KEY, 'statement', month], queryFn: () => doctorShareService.statement(month) })
  const data = list.data
  const close = useMutation({
    mutationFn: () => doctorShareService.close(month, data!.total),
    onSuccess: () => setClosing(false),
    onSettled: () => qc.invalidateQueries({ queryKey: [KEY] }),
  })
  if (open) return <Charges month={month} doctor={open} onBack={() => setOpen(null)} />
  return (
    <ListState list={list} isEmpty={!data} empty={NOTHING}>
      {data && (
        <div className="space-y-4">
          <State of={data} />
          <div className="flex flex-wrap gap-3">
            {data.doctors.length > 0 && <button type="button" className={PLAIN} onClick={() => download(`doctor-share-${month.slice(0, 7)}.csv`, [
              [...COLUMNS], ...data.doctors.map(r => [r.doctor_name, String(r.patients), r.fees, ...AMOUNTS.map(a => r[a])])])}>Download</button>}
            {data.can_close && <button type="button" onClick={() => { close.reset(); setClosing(true) }} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white">Close the month</button>}
          </div>
          {!data.doctors.length ? NOTHING : (
            <div className={BOX}>
              <ListTable className="w-full text-sm">
                <Head names={[...COLUMNS]} from={1} />
                <tbody className="divide-y divide-gray-100">
                  {data.doctors.map(r => (
                    <tr key={r.doctor_id}>
                      <td className="px-4 py-3"><button type="button" onClick={() => setOpen(r)} className={`${LINK} text-left`}>{r.doctor_name}</button></td>
                      <td className={money}>{r.patients}</td>
                      <td className={money}>{rupees(r.fees)}</td>
                      {AMOUNTS.map(a => <td key={a} className={`${money} ${a === 'share' ? 'font-semibold' : ''} ${Number(r[a]) < 0 ? 'text-red-700' : ''}`}>{rupees(r[a])}</td>)}
                    </tr>
                  ))}
                </tbody>
              </ListTable>
            </div>
          )}
          {closing && (
            <ConfirmDialog title={`Close ${monthText(month)}?`} confirmLabel="Close the month" pending={close.isPending} onClose={() => setClosing(false)} onConfirm={() => close.mutate()}
              error={close.error ? serverMessage(close.error, 'The month was not closed.') : undefined}>
              The statement of {rupees(data.total)} stays as it is now and cannot be opened again. Payments and refunds that come later count in the next month.
            </ConfirmDialog>
          )}
        </div>
      )}
    </ListState>
  )
}

const amountWrong = (v: string) => !/^\d{1,8}(\.\d{1,2})?$/.test(v)
const partWrong = (kind: PartKind, v: string) => amountWrong(v) || (kind === 'percent' && Number(v) > 100)
const partText = (kind: PartKind, v: string, each: string) => (kind === 'percent' ? `${Number(v)}%` : `${rupees(v)} ${each}`)

function termsText(t: ShareTerms) {
  if (!t.is_consultant) return 'Resident, no share'
  const rest = `the hospital keeps ${partText(t.hospital_kind, t.hospital_part, 'of each consultation')}`
  return Number(t.monthly_amount) ? `${rupees(t.monthly_amount)} a month${t.guaranteed ? '' : ' if the fees reach it'}, then ${rest}` : `Consultant: ${rest}`
}
const procedureText = (p: ProcedurePart) => (Number(p.doctor_part) ? `${partText(p.doctor_kind, p.doctor_part, 'each')} to the doctor` : 'No share')

const Buttons = ({ disabled, pending, onSave, onClose }: { disabled: boolean; pending: boolean; onSave: () => void; onClose: () => void }) => (
  <div className="flex justify-end gap-3">
    <button type="button" onClick={onClose} className={PLAIN}>Cancel</button>
    <button type="button" disabled={pending || disabled} onClick={onSave} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{pending ? 'Saving…' : 'Save'}</button>
  </div>
)

/** A month that is closed is refused by the server. */
function FromMonth({ value, onChange }: { value: string; onChange: (month: string) => void }) {
  const [months] = useState(() => Array.from({ length: 7 }, (_, i) => monthAgo(3 - i)))
  return <FormField label="From the month"><select value={value} onChange={e => onChange(e.target.value)} className={FIELD}>{months.map(m => <option key={m} value={m}>{monthText(m)}</option>)}</select></FormField>
}

function PartFields({ label, each, kind, part, onKind, onPart }: { label: string; each: string; kind: PartKind; part: string; onKind: (k: PartKind) => void; onPart: (v: string) => void }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <FormField label={label} error={part && partWrong(kind, part) ? (kind === 'percent' ? 'Enter 0 to 100.' : 'Enter an amount.') : undefined}>
        <input inputMode="decimal" value={part} onChange={e => onPart(e.target.value.trim())} className={FIELD} />
      </FormField>
      <FormField label="Counted as">
        <select value={kind} onChange={e => onKind(e.target.value as PartKind)} className={FIELD}><option value="amount">{`Rupees ${each}`}</option><option value="percent">Percent of the full fee</option></select>
      </FormField>
    </div>
  )
}

const DIALOG = 'max-h-[90vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-xl bg-white p-6 shadow-xl'

function TermsDialog({ doctor, onClose }: { doctor: DoctorTerms; onClose: () => void }) {
  const qc = useQueryClient()
  const start = doctor.later.at(-1) ?? doctor.current
  const [consultant, setConsultant] = useState(start?.is_consultant ?? true)
  const [monthly, setMonthly] = useState(start ? String(Number(start.monthly_amount)) : '')
  const [guaranteed, setGuaranteed] = useState(start?.guaranteed ?? true)
  const [kind, setKind] = useState<PartKind>(start?.hospital_kind ?? 'amount')
  const [part, setPart] = useState(start ? String(Number(start.hospital_part)) : '')
  const [since, setSince] = useState(monthAgo(0))
  const save = useMutation({
    mutationFn: () => doctorShareService.saveTerms(doctor.doctor_id, consultant
      ? { effective_from: since, is_consultant: true, monthly_amount: monthly, guaranteed, hospital_kind: kind, hospital_part: part }
      : { effective_from: since, is_consultant: false, monthly_amount: '0', guaranteed: false, hospital_kind: 'percent', hospital_part: '0' }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: [KEY] }); onClose() },
  })
  return (
    <Dialog label={`Share of ${doctor.doctor_name}`} onClose={onClose} className={DIALOG}>
      <h2 className="text-lg font-semibold text-gray-900">Share of {doctor.doctor_name}</h2>
      <FormField label="This doctor is a">
        <select value={consultant ? 'yes' : 'no'} onChange={e => setConsultant(e.target.value === 'yes')} className={FIELD}><option value="yes">Consultant</option><option value="no">Resident, no share</option></select>
      </FormField>
      {consultant && <>
        <FormField label="Fixed amount a month (₹, 0 for none)" error={monthly && amountWrong(monthly) ? 'Enter an amount.' : undefined}>
          <input inputMode="decimal" value={monthly} onChange={e => setMonthly(e.target.value.trim())} className={FIELD} />
        </FormField>
        <p className="text-sm text-gray-700">The full consultation fees go to the doctor until they reach this amount.</p>
        {Number(monthly) > 0 && (
          <label className="flex items-start gap-2 text-sm text-gray-900"><input type="checkbox" className="mt-1" checked={guaranteed} onChange={e => setGuaranteed(e.target.checked)} />Pay it also in a month when the fees do not reach it</label>
        )}
        <PartFields label="After that the hospital keeps" each="of each consultation" kind={kind} part={part} onKind={setKind} onPart={setPart} />
      </>}
      <FromMonth value={since} onChange={setSince} />
      {save.error && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'This was not saved.')}</p>}
      <Buttons disabled={consultant && (amountWrong(monthly) || partWrong(kind, part))} pending={save.isPending} onSave={() => save.mutate()} onClose={onClose} />
    </Dialog>
  )
}

function ProcedureDialog({ procedure, onClose }: { procedure: ProcedureShares; onClose: () => void }) {
  const qc = useQueryClient()
  const start = procedure.later.at(-1) ?? procedure.current
  const [kind, setKind] = useState<PartKind>(start?.doctor_kind ?? 'percent')
  const [part, setPart] = useState(start ? String(Number(start.doctor_part)) : '')
  const [since, setSince] = useState(monthAgo(0))
  const save = useMutation({
    mutationFn: () => doctorShareService.saveProcedure(procedure.service_id, { effective_from: since, doctor_kind: kind, doctor_part: part }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: [KEY] }); onClose() },
  })
  return (
    <Dialog label={`Share of ${procedure.name}`} onClose={onClose} className={DIALOG}>
      <h2 className="text-lg font-semibold text-gray-900">Share of {procedure.name}</h2>
      <PartFields label="The consultant who does it gets" each="each time" kind={kind} part={part} onKind={setKind} onPart={setPart} />
      <FromMonth value={since} onChange={setSince} />
      {save.error && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'This was not saved.')}</p>}
      <Buttons disabled={partWrong(kind, part)} pending={save.isPending} onSave={() => save.mutate()} onClose={onClose} />
    </Dialog>
  )
}

/** What was agreed, for doctors or for procedures: today's and what comes later. */
function Agreed<T extends { later: L[] }, L extends { effective_from: string }>({ list, first, idOf, nameOf, noteOf, now, later, onChange }: {
  list: UseQueryResult<T[]>; first: string; idOf: (row: T) => string; nameOf: (row: T) => string; noteOf: (row: T) => string | null | undefined
  now: (row: T) => string; later: (row: L) => string; onChange: (row: T) => void
}) {
  const admin = useHasRole('hospital_admin')
  return (
    <ListState list={list} isEmpty={!list.data?.length} empty={<p className={`${BOX} p-8 text-center text-sm text-gray-600`}>None yet.</p>}>
      <div className={BOX}>
        <ListTable actions={admin} className="w-full text-sm">
          <Head names={[first, 'This month', 'Later', ...(admin ? ['Actions'] : [])]} from={9} />
          <tbody className="divide-y divide-gray-100">
            {list.data?.map(r => (
              <tr key={idOf(r)}>
                <td className="px-4 py-3">{nameOf(r)}<span className="block text-xs text-gray-600">{noteOf(r)}</span></td>
                <td className="px-4 py-3">{now(r)}</td>
                <td className="px-4 py-3">{r.later.length ? r.later.map(l => <span key={l.effective_from} className="block">From {monthText(l.effective_from)}: {later(l)}</span>) : 'No change'}</td>
                {admin && <td className="px-4 py-3"><button type="button" aria-label={`Change the share of ${nameOf(r)}`} onClick={() => onChange(r)} className={LINK}>Change</button></td>}
              </tr>
            ))}
          </tbody>
        </ListTable>
      </div>
    </ListState>
  )
}

function Doctors() {
  const [editing, setEditing] = useState<DoctorTerms | null>(null)
  const list = useQuery({ queryKey: [KEY, 'terms'], queryFn: doctorShareService.terms })
  return (
    <div className="space-y-4">
      <p className="text-sm text-gray-700">The full fee counts, without GST and before discounts. Free follow-ups, lab tests and medicines never give a share. What a consultation inside a check-up package brings is set with the package, under Services and Prices, and counts towards the fixed amount. Procedures come on top.</p>
      <Agreed list={list} first="Doctor" idOf={r => r.doctor_id} nameOf={r => r.doctor_name} noteOf={r => r.specialization} now={r => (r.current ? termsText(r.current) : 'Not set, no share')} later={termsText} onChange={setEditing} />
      {editing && <TermsDialog doctor={editing} onClose={() => setEditing(null)} />}
    </div>
  )
}

function Procedures() {
  const [editing, setEditing] = useState<ProcedureShares | null>(null)
  const list = useQuery({ queryKey: [KEY, 'procedures'], queryFn: doctorShareService.procedures })
  return (
    <div className="space-y-4">
      <p className="text-sm text-gray-700">A consultant who does one of these gets this on top of the consultations.</p>
      <Agreed list={list} first="Procedure" idOf={r => r.service_id} nameOf={r => r.name} noteOf={r => r.code} now={r => (r.current ? procedureText(r.current) : 'Not set, no share')} later={procedureText} onChange={setEditing} />
      {editing && <ProcedureDialog procedure={editing} onClose={() => setEditing(null)} />}
    </div>
  )
}

const TABS = [['statement', 'Monthly statement'], ['doctors', 'Doctors'], ['procedures', 'Procedures']] as const

export default function DoctorSharePage() {
  const finance = useHasRole('billing_officer', 'hospital_admin')
  const [months] = useState(MONTHS)
  const [month, setMonth] = useState(months[finance ? 1 : 0])      // finance works on the month that is over
  const [tab, setTab] = useState<(typeof TABS)[number][0]>('statement')
  return (
    <div className="max-w-6xl space-y-5 p-6">
      <PageHeader title="Doctor share" />
      {finance && (
        <div className="flex flex-wrap gap-2">
          {TABS.map(([id, label]) => (
            <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}
              className={`rounded-lg px-4 py-2 text-sm font-medium ${tab === id ? 'bg-primary text-white' : 'border border-gray-300 bg-white text-gray-700'}`}>{label}</button>
          ))}
        </div>
      )}
      {tab === 'doctors' ? <Doctors /> : tab === 'procedures' ? <Procedures /> : (
        <>
          <div className="max-w-xs">
            <FormField label="Month"><select value={month} onChange={e => setMonth(e.target.value)} className={FIELD}>{months.map(m => <option key={m} value={m}>{monthText(m)}</option>)}</select></FormField>
          </div>
          {finance ? <Statement key={month} month={month} /> : <Mine month={month} />}
        </>
      )}
    </div>
  )
}
