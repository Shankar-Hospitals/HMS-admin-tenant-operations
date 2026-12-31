/** HMS-R042: every charge of a visit on one page, to print or to go through with the patient. */
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { billingService } from '@/services/clinicalService'
import { visitService } from '@/services/visitService'
import { useAuthStore } from '@/features/auth/authStore'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import PageHeader from '@/components/shared/PageHeader'
import StatusBadge from '@/components/shared/StatusBadge'
import { identityText } from '@/lib/patientLabel'
import { rupees } from './money'

export default function VisitStatementView({ visitId }: { visitId: string }) {
  const hospital = useAuthStore(state => state.user?.hospitalName)
  const { data: visit } = useQuery({ queryKey: ['visit', visitId], queryFn: () => visitService.get(visitId) })
  const list = useQuery({ queryKey: ['billing', 'statement', visitId], queryFn: () => billingService.statement(visitId) })
  const statement = list.data
  const cell = 'px-3 py-2'
  const totals: [string, string][] = statement ? [
    ['Charges', statement.subtotal], ['Discount', statement.discount], ['GST', statement.tax], ['Total', statement.total],
    ['Paid', statement.paid_amount], ...(Number(statement.refunded_amount) > 0 ? [['Returned', statement.refunded_amount] as [string, string]] : []), ['Still to pay', statement.balance],
  ] : []
  return (
    <div className="print-area flex max-w-4xl flex-col gap-5 p-6">
      {hospital && <p className="hidden text-lg font-semibold print:block">{hospital}</p>}
      <PageHeader title="Statement of the visit" note="Every open and paid bill of this visit. Cancelled and fully refunded bills are left out. This is not a tax invoice.">
        <Link to={`/billing?visitId=${visitId}`} className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 print:hidden">Back to the bill</Link>
        <button type="button" disabled={!statement?.invoices.length} onClick={() => window.print()} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50 print:hidden">Print</button>
      </PageHeader>
      {/* Goes home with the patient: who and when, nothing clinical. */}
      {visit && (
        <div>
          <h2 className="text-lg font-semibold text-gray-900">{visit.patient_name}</h2>
          <p className="text-sm text-gray-700">{[identityText(visit), visit.created_at && `Visit of ${new Date(visit.created_at).toLocaleDateString('en-IN', { dateStyle: 'medium' })}`].filter(Boolean).join(' · ')}</p>
        </div>
      )}
      <ListState list={list} isEmpty={!statement?.invoices.length} empty={<p className="text-sm text-gray-600">There is no open or paid bill on this visit.</p>}>
        {statement?.invoices.map(bill => (
          <section key={bill.id} className="overflow-hidden rounded-xl border border-gray-200 bg-white">
            <div className="flex flex-wrap items-center justify-between gap-2 bg-gray-50 px-3 py-2">
              <h3 className="text-sm font-semibold text-gray-900">{bill.source?.startsWith('pharmacy') ? 'Pharmacy bill' : 'Hospital bill'}{bill.receipt_number && ` ${bill.receipt_number}`}</h3>
              <StatusBadge kind="bill" status={bill.status} />
            </div>
            <ListTable className="w-full text-sm">
              <thead className="text-left text-xs text-gray-600"><tr>{['Service', 'Quantity', 'Rate', 'Discount', 'GST', 'Amount'].map(h => <th key={h} className={`${cell} font-medium`}>{h}</th>)}</tr></thead>
              <tbody className="divide-y divide-gray-100">
                {bill.lines.map(line => (
                  <tr key={line.id}>
                    <td className={cell}>{line.description}{line.details?.service_code && <span className="block text-xs text-gray-600">{line.details.service_code}</span>}</td><td className={cell}>{Number(line.qty)}</td><td className={cell}>{rupees(line.rate)}</td>
                    <td className={cell}>{rupees(line.discount)}</td><td className={cell}>{Number(line.gst_rate)}%</td><td className={`${cell} font-medium`}>{rupees(line.total)}</td>
                  </tr>
                ))}
              </tbody>
            </ListTable>
          </section>
        ))}
        <dl className="ml-auto mt-5 w-full max-w-xs space-y-1 text-sm">
          {totals.map(([label, value]) => (
            <div key={label} className={`flex justify-between ${label === 'Still to pay' ? 'border-t border-gray-200 pt-2 text-base font-semibold' : ''}`}><dt>{label}</dt><dd>{rupees(value)}</dd></div>
          ))}
        </dl>
      </ListState>
    </div>
  )
}
