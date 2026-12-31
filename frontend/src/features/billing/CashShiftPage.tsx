/**
 * Cash shift (A-16): open a shift before taking money at a counter, see what the system has recorded,
 * and close it with the counted amount per payment mode. Refunds handed back during the shift are taken off the
 * expected amount (A-50). Admins also see the day-end report.
 */
import { useHasRole } from '@/lib/roles'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { cashShiftService } from '@/services/cashShiftService'
import ListTable from '@/components/shared/ListTable'
import PageHeader from '@/components/shared/PageHeader'
import { ACCOUNT_LABELS, rupees } from './money'

const MODES = ['cash', 'upi', 'card', 'insurance']
const REPORT_ROLES = ['billing_officer', 'hospital_admin']

function detail(err: unknown) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : 'Something went wrong.'
}

export default function CashShiftPage() {
  const qc = useQueryClient()
  const seesReport = useHasRole(...REPORT_ROLES)
  const [float, setFloat] = useState('0')
  const [counted, setCounted] = useState<Record<string, string>>({})
  const [remarks, setRemarks] = useState('')
  const { data: shift, isLoading } = useQuery({ queryKey: ['cash-shift'], queryFn: cashShiftService.current })
  const report = useQuery({ queryKey: ['cash-shift', 'day-end'], queryFn: () => cashShiftService.dayEnd(),
    enabled: seesReport })
  const refresh = () => qc.invalidateQueries({ queryKey: ['cash-shift'] })
  const open = useMutation({ mutationFn: () => cashShiftService.open(float.trim() || '0'), onSuccess: refresh })
  const close = useMutation({
    mutationFn: () => cashShiftService.close(shift!.id,
      Object.fromEntries(Object.entries(counted).filter(([, v]) => v !== '').map(([k, v]) => [k, v.trim()])),
      remarks || undefined),
    onSuccess: () => { setCounted({}); setRemarks(''); refresh() },
  })
  const error = open.error ?? close.error

  return (
    <div className="p-6 max-w-3xl space-y-6">
      <PageHeader title="Cash shift" />
      {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{detail(error)}</div>}
      {isLoading ? <p className="text-sm text-gray-500">Loading…</p> : !shift ? (
        <div className="rounded-xl border border-gray-200 bg-white p-5 space-y-3">
          <p className="text-sm text-gray-600">You have no open shift. Open one before collecting payments.</p>
          <label className="block text-sm text-gray-700">Opening cash float (₹)
            <input aria-label="Opening float" type="number" min="0" value={float} onChange={e => setFloat(e.target.value)}
              className="mt-1 w-40 rounded-lg border border-gray-300 px-3 py-1.5 text-sm" />
          </label>
          <button onClick={() => open.mutate()} disabled={open.isPending}
            className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50">Open shift</button>
        </div>
      ) : (
        <div className="rounded-xl border border-gray-200 bg-white p-5 space-y-3">
          <p className="text-sm text-gray-600">Open since {new Date(shift.opened_at).toLocaleString()} · float ₹{shift.opening_float}</p>
          <ListTable cards={false} className="w-full text-sm">
            <thead><tr className="text-left text-gray-500"><th>Mode</th><th>Recorded</th><th>Refunded</th><th>Counted</th></tr></thead>
            <tbody>
              {MODES.map(mode => (
                <tr key={mode}>
                  <td className="py-1 capitalize">{mode}</td>
                  <td>₹{shift.collections[mode] ?? '0.00'}{mode === 'cash' ? ' + float' : ''}</td>
                  <td>{shift.refunds?.[mode] ? `− ₹${shift.refunds[mode]}` : '—'}</td>
                  <td><input aria-label={`Counted ${mode}`} type="number" min="0" value={counted[mode] ?? ''}
                    onChange={e => setCounted(c => ({ ...c, [mode]: e.target.value }))}
                    className="w-32 rounded-lg border border-gray-300 px-2 py-1" /></td>
                </tr>
              ))}
            </tbody>
          </ListTable>
          <textarea aria-label="Remarks" placeholder="Remarks (required when the count differs)" value={remarks}
            onChange={e => setRemarks(e.target.value)} className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
          <button onClick={() => close.mutate()} disabled={close.isPending}
            className="rounded-lg bg-green-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">Close shift</button>
        </div>
      )}
      {report.data && (
        <div className="rounded-xl border border-gray-200 bg-white p-5 space-y-2">
          <h2 className="font-semibold text-gray-900">Day-end report — {report.data.date}</h2>
          <p className="text-sm text-gray-600">{report.data.shifts.length} shifts ({report.data.open_shifts} still open) ·
            collected ₹{report.data.collections_total} · refunded ₹{report.data.refunds_total ?? '0.00'} ·
            net ₹{report.data.net_total ?? report.data.collections_total} · variance ₹{report.data.total_variance} ·
            online/not in a shift ₹{report.data.not_in_shift_total}</p>
          {report.data.dues_total != null && <p className="text-sm text-gray-600">Still to collect on today&apos;s bills: ₹{report.data.dues_total} ({report.data.dues_count} bills)</p>}
          <ul className="text-sm text-gray-700">
            {Object.entries(report.data.collections_by_mode).map(([m, v]) => <li key={m} className="capitalize">{m}: ₹{v}</li>)}
          </ul>
          {/* Only where a department has an account of its own. */}
          {report.data.accounts?.some(a => a.account !== 'hospital') && (
            <div className="space-y-1 pt-2">
              <h3 className="text-sm font-semibold text-gray-900">By payment account</h3>
              <ListTable className="w-full text-sm">
                <thead className="text-left text-xs text-gray-600"><tr>{['Account', 'Collected', 'Of which online', 'Refunded', 'Net'].map(h => <th key={h} className="py-1 pr-3 font-medium">{h}</th>)}</tr></thead>
                <tbody>
                  {report.data.accounts.map(a => (
                    <tr key={a.account}>
                      {[ACCOUNT_LABELS[a.account] ?? a.account, ...[a.collected, a.collected_online, a.refunded, a.net].map(rupees)].map((v, i) => <td key={i} className="py-1 pr-3">{v}</td>)}
                    </tr>
                  ))}
                </tbody>
              </ListTable>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
