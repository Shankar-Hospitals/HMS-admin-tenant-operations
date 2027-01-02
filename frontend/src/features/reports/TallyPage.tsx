/** A-33 (HMS-R053): the books of a day as a file that Tally imports. Totals only, no patient is in it. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import PageHeader from '@/components/shared/PageHeader'
import { serverMessage } from '@/lib/serverMessage'
import { tallyService, type TallyNames, type TallyOverview } from '@/services/tallyService'

const FIELD = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const BOX = 'space-y-4 rounded-xl border border-gray-200 bg-white p-5'
const MAIN = 'rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50'
const LABELS: Record<string, string> = {
  billed: 'Bills of the day', credited: 'Credit notes and returns', received: 'Money received', refunded: 'Money given back',
  patients: 'What patients owe', income_consultation: 'Consultations', income_lab: 'Lab tests', income_procedure: 'Procedures', income_package: 'Check-up packages',
  income_card: 'Health cards', income_pharmacy: 'Medicines on prescription', income_counter: 'Medicines at the counter', income_other: 'Other charges',
  cgst: 'Central GST', sgst: 'State GST', igst: 'Integrated GST', money_cash: 'Cash', money_upi: 'UPI', money_card: 'Card', money_online: 'Razorpay, hospital',
  money_online_pharmacy: 'Razorpay, pharmacy', money_online_lab: 'Razorpay, lab', money_other: 'Any other way',
}
const dayText = (day: string) => new Date(`${day}T00:00:00`).toLocaleDateString('en-IN')
const dayAfter = (day: string) => { const d = new Date(`${day}T00:00:00`); d.setDate(d.getDate() + 1); return d.toLocaleDateString('en-CA') }

/** A refused download comes as a blob, so its words have to be read out first. */
async function refusal(error: unknown): Promise<never> {
  const response = (error as { response?: { data?: unknown } }).response
  if (response?.data instanceof Blob) { try { response.data = JSON.parse(await response.data.text()) } catch { /* no words in it */ } }
  throw error
}

function MakeFile({ overview }: { overview: TallyOverview }) {
  const qc = useQueryClient()
  const { last_day, yesterday, changed } = overview
  const [first, setFirst] = useState(last_day && last_day < yesterday ? dayAfter(last_day) : yesterday)
  const [last, setLast] = useState(yesterday)
  const make = useMutation({
    mutationFn: () => tallyService.file(first, last).catch(refusal),
    onSuccess: blob => {
      const url = URL.createObjectURL(blob)
      Object.assign(document.createElement('a'), { href: url, download: `tally-${first}-to-${last}.xml` }).click()
      URL.revokeObjectURL(url)
      qc.invalidateQueries({ queryKey: ['tally'], exact: true })
    },
  })
  return (
    <section aria-label="File for Tally" className={BOX}>
      <p className="text-sm text-gray-900">{last_day ? <>The last day in a file is <strong>{dayText(last_day)}</strong>.</> : 'No file was made yet. Choose the day on which Tally starts to get its figures from HMS.'}</p>
      {changed.length > 0 && <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900">Changed since they were in a file: {changed.map(dayText).join(', ')}. The next file holds these days again, and Tally replaces them.</p>}
      <div className="grid max-w-xl gap-4 sm:grid-cols-2">
        <FormField label="From"><input type="date" max={last} value={first} onChange={e => setFirst(e.target.value)} className={FIELD} /></FormField>
        <FormField label="To"><input type="date" min={first} max={yesterday} value={last} onChange={e => setLast(e.target.value)} className={FIELD} /></FormField>
      </div>
      <button type="button" disabled={make.isPending || !first || !last} onClick={() => make.mutate()} className={MAIN}>{make.isPending ? 'Making the file…' : 'Download the file'}</button>
      {make.isError && <p role="alert" className="text-sm text-red-700">{serverMessage(make.error, 'The file was not made.')}</p>}
      <p className="text-sm text-gray-700">In Tally, import it under Import, Transactions. Each day has one voucher for the bills, one for credit notes, one for money received and one for money given back. Importing a day again changes its vouchers and adds none.</p>
    </section>
  )
}

function Names({ start }: { start: TallyNames }) {
  const qc = useQueryClient()
  const [names, setNames] = useState(start)
  const save = useMutation({ mutationFn: () => tallyService.saveNames(names), onSuccess: saved => { qc.setQueryData(['tally', 'names'], saved); setNames(saved) } })
  const empty = [...Object.values(names.ledgers), ...Object.values(names.voucher_types)].some(n => !n.trim())
  const fields = (group: keyof TallyNames) => (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {Object.entries(names[group]).map(([key, name]) => (
        <FormField key={key} label={LABELS[key] ?? key} error={name.trim() ? undefined : 'Enter the name in Tally.'}>
          <input maxLength={100} value={name} onChange={e => { save.reset(); setNames(all => ({ ...all, [group]: { ...all[group], [key]: e.target.value } })) }} className={FIELD} />
        </FormField>
      ))}
    </div>
  )
  return (
    <section aria-label="Names in Tally" className={BOX}>
      <h2 className="text-lg font-semibold text-gray-900">Names in Tally</h2>
      <p className="text-sm text-gray-700">Each name must be exactly as it is in Tally, and the ledger must exist there before the first import. Two lines can have the same ledger.</p>
      <h3 className="text-sm font-semibold text-gray-900">Ledgers</h3>
      {fields('ledgers')}
      <h3 className="text-sm font-semibold text-gray-900">Voucher types</h3>
      {fields('voucher_types')}
      <div className="flex items-center gap-3">
        <button type="button" disabled={save.isPending || empty} onClick={() => save.mutate()} className={MAIN}>{save.isPending ? 'Saving…' : 'Save the names'}</button>
        {save.isSuccess && <p role="status" className="text-sm text-green-800">Saved.</p>}
      </div>
      {save.isError && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'The names were not saved.')}</p>}
    </section>
  )
}

export default function TallyPage() {
  const overview = useQuery({ queryKey: ['tally'], queryFn: tallyService.overview })
  const names = useQuery({ queryKey: ['tally', 'names'], queryFn: tallyService.names })
  return (
    <div className="max-w-6xl space-y-5 p-6">
      <PageHeader title="Tally" />
      <ListState list={overview} isEmpty={!overview.data} empty={null}>{overview.data && <MakeFile key={overview.data.last_day ?? ''} overview={overview.data} />}</ListState>
      <ListState list={names} isEmpty={!names.data} empty={null}>{names.data && <Names start={names.data} />}</ListState>
    </div>
  )
}
