/**
 * Billing Screen
 *
 * Route: /billing (dues and search, BillingHome) and /billing?visitId=<uuid>[&invoiceId=<uuid>]
 * - Shows consultation + prescription details
 * - Adds charges to the visit's one open bill (A-14); GST is computed per line on the server
 * - Processes payment (cash / UPI / card)
 * - Closes the visit
 */
import { useState, useEffect } from 'react'
import { Link, useSearchParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { fromProxy } from '@/lib/connectionStore'
import { serverMessage } from '@/lib/serverMessage'
import { visitService } from '@/services/visitService'
import { billingService } from '@/services/clinicalService'
import type { Invoice } from '@/types/common'
import BillingHome from './BillingHome'
import { ProceduresToBill } from '@/features/procedures/ProcedurePanels'
import OpinionDesk from '@/features/opinions/OpinionDesk'
import PatientHeader from '@/components/shared/PatientHeader'

const PAYMENT_METHODS = [
  { value: 'cash', label: 'Cash', icon: '💵' },
  { value: 'upi', label: 'UPI', icon: '📱' },
  { value: 'card', label: 'Card', icon: '💳' },
  // Insurance comes back with claims (HMS-R052).
]

interface LineItemRow {
  description: string
  amount: string
}

export default function BillingPage() {
  const [params] = useSearchParams()
  const visitId = params.get('visitId') ?? ''
  if (!visitId) return <BillingHome />
  // A new visit or bill starts from a clean form.
  return <VisitBilling key={`${visitId}/${params.get('invoiceId') ?? ''}`} visitId={visitId} />
}

function VisitBilling({ visitId }: { visitId: string }) {
  const [params] = useSearchParams()
  const invoiceId = params.get('invoiceId') ?? ''
  const invoiceSource = params.get('source') ?? ''
  const returnTo = params.get('returnTo') ?? ''
  const navigate = useNavigate()
  const qc = useQueryClient()

  const [lineItems, setLineItems] = useState<LineItemRow[]>([
    { description: 'Consultation Fee', amount: '' },
  ])
  const [consultationFeeFixed, setConsultationFeeFixed] = useState(false)
  const [discount, setDiscount] = useState('0')
  const [paymentMethod, setPaymentMethod] = useState('cash')
  const [invoice, setInvoice] = useState<Invoice | null>(null)
  const [step, setStep] = useState<'build' | 'confirm' | 'paid'>('build')

  const { data: visit } = useQuery({
    queryKey: ['visit', visitId],
    queryFn: () => visitService.get(visitId),
  })

  const { data: visitInvoices } = useQuery({
    queryKey: ['billing', visitId],
    queryFn: () => billingService.listByVisit(visitId),
    enabled: !!invoiceSource || !!invoiceId,
  })

  // A-14: one open bill per visit. New charges are added to it, so do not pre-fill a consultation fee it already has.
  const { data: openBill } = useQuery({
    queryKey: ['billing', 'open', visitId],
    queryFn: () => billingService.getOpenBill(visitId),
    enabled: !invoiceSource,
    retry: false,
  })
  const billHasConsultation = !!openBill?.line_items?.some(li => li.source === 'consultation')

  useEffect(() => {
    if (!invoiceSource || invoice) return
    // A-14: lab/consultation charges are lines on the visit's consolidated bill (source 'visit')
    const existingInvoice = visitInvoices?.find(item => item.source === invoiceSource)
      ?? visitInvoices?.find(item => item.source === 'visit' && !['cancelled', 'refunded'].includes(item.status)
        && !!item.line_items?.some(line => line.source === invoiceSource))
    if (!existingInvoice) return
    setInvoice(existingInvoice)
    setStep(existingInvoice.status === 'paid' ? 'paid' : 'confirm')
  }, [invoice, invoiceSource, visitInvoices])

  // HMS-R009: opened from the billing home, straight at that bill
  const chosen = invoiceId ? visitInvoices?.find(item => item.id === invoiceId) : undefined
  useEffect(() => {
    if (!chosen) return
    setInvoice(chosen)
    setStep(chosen.status === 'paid' ? 'paid' : 'confirm')
  // Once: a later refresh must not take the cashier back to this step.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chosen?.id])

  // Auto-fill consultation fee from doctor's settings on first load
  useEffect(() => {
    if (billHasConsultation && !consultationFeeFixed) {
      setLineItems([{ description: '', amount: '' }])
      setConsultationFeeFixed(true)
      return
    }
    if (openBill === undefined && !invoiceSource) return
    if (visit?.doctor_consultation_fee != null && !consultationFeeFixed) {
      setLineItems([{ description: `Consultation Fee — ${visit.doctor_name ?? 'Doctor'}`, amount: String(visit.doctor_consultation_fee) }])
      setConsultationFeeFixed(true)
    }
  }, [visit, consultationFeeFixed, openBill, billHasConsultation, invoiceSource])

  const subtotal = lineItems.reduce((sum, item) => sum + (parseFloat(item.amount) || 0), 0)
  const discountAmt = parseFloat(discount) || 0
  const total = Math.max(subtotal - discountAmt, 0)

  const { mutate: createInvoice, isPending: creating, error: createError } = useMutation({
    mutationFn: () => billingService.createInvoice({
      visit_id: visitId,
      line_items: lineItems
        .filter(li => li.description && li.amount)
        .map(li => ({ description: li.description, amount: parseFloat(li.amount) })),
      discount: discountAmt,
    }),
    onSuccess: (inv) => {
      setInvoice(inv)
      setStep('confirm')
    },
  })

  const { mutate: processPayment, isPending: paying, error: payError, reset: resetPayment } = useMutation({
    mutationFn: () => billingService.pay(invoice!.id, paymentMethod),
    onSuccess: (paid) => {
      setInvoice(paid)
      setStep('paid')
      qc.invalidateQueries({ queryKey: ['visits'] })
    },
  })

  const { mutate: syncPayment, isPending: syncing, error: syncError, reset: resetSync } = useMutation({
    mutationFn: () => billingService.syncPayment(invoice!.id),
    onSuccess: (paid) => {
      setInvoice(paid)
      setStep('paid')
      qc.invalidateQueries({ queryKey: ['visits'] })
    },
  })

  // Auto-sync when confirm step opens and invoice was created via Razorpay (POS kiosk)
  useEffect(() => {
    if (step === 'confirm' && invoice?.razorpay_order_id && invoice?.status === 'draft') {
      syncPayment()
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, invoice?.id])

  const addRow = () => setLineItems(prev => [...prev, { description: '', amount: '' }])
  const updateRow = (i: number, field: 'description' | 'amount', val: string) =>
    setLineItems(prev => prev.map((r, idx) => idx === i ? { ...r, [field]: val } : r))
  const removeRow = (i: number) => setLineItems(prev => prev.filter((_, idx) => idx !== i))

  return (
    <div className="p-6 max-w-3xl space-y-6">
      <div className="flex items-center justify-between">
        <div className="min-w-0 space-y-2">
          <h1 className="text-2xl font-semibold text-gray-900">Billing</h1>
          {visit && <PatientHeader patient={visit} as="h2" />}
        </div>
        {step === 'paid' && (
          <button onClick={() => navigate(returnTo === 'queue' ? '/queue' : returnTo === 'nurse' ? '/nurse' : '/billing')}
            className="bg-green-600 text-white px-4 py-2 rounded-lg text-sm font-medium hover:bg-green-700">
            {returnTo === 'queue' ? 'Back to Queue' : returnTo === 'nurse' ? 'Back to Nurse Station' : 'New Billing'}
          </button>
        )}
      </div>

      {invoiceSource && visitInvoices && !invoice && (
        <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          No {invoiceSource.replaceAll('_', ' ')} invoice is available for this visit.
        </div>
      )}

      {/* Success state */}
      {step === 'paid' && invoice && (
        <div className="bg-green-50 border border-green-200 rounded-xl p-8 text-center">
          <div className="w-16 h-16 bg-green-100 rounded-full flex items-center justify-center mx-auto mb-4">
            <svg className="w-8 h-8 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
          </div>
          <h2 className="text-xl font-bold text-green-800 mb-2">Payment Received</h2>
          <p className="text-green-700 text-sm mb-1">
            {invoice.payment_method === 'follow_up'
              ? <span className="font-semibold">Free follow-up — consultation fee waived</span>
              : <>₹{invoice.total.toFixed(2)} paid via <span className="font-semibold capitalize">{invoice.payment_method?.replace('_', ' ')}</span></>
            }
          </p>
          <p className="text-xs text-green-600">
            {returnTo === 'queue'
              ? 'Patient added to nurse queue.'
              : returnTo === 'nurse'
              ? 'Additional charges billed.'
              : 'Visit closed. Patient discharge complete.'}
          </p>
        </div>
      )}

      {step === 'build' && <ProceduresToBill visitId={visitId} />}
      {step === 'build' && <OpinionDesk visitId={visitId} />}

      {/* Building invoice */}
      {step === 'build' && (
        <>
          {openBill && (
            <div className="bg-white rounded-xl border border-gray-200 p-5 space-y-2">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-gray-700">Already on this visit&apos;s bill</h2>
                <span className="text-xs text-gray-500 capitalize">{openBill.status.replace('_', ' ')}</span>
              </div>
              {openBill.line_items?.map((li, i) => (
                <SumRow key={i} label={li.description} value={`₹${Number(li.amount).toFixed(2)}`} />
              ))}
              <SumRow label="Paid" value={`₹${Number(openBill.paid_amount).toFixed(2)}`} />
              {Number(openBill.balance) > 0 && (
                <button onClick={() => { setInvoice(openBill); setStep('confirm') }}
                  className="text-xs text-primary hover:underline font-medium">
                  Collect balance ₹{Number(openBill.balance).toFixed(2)} without adding charges
                </button>
              )}
            </div>
          )}
          <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
            <div className="px-5 py-3 bg-gray-50 border-b border-gray-200 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-gray-700">Invoice Line Items</h2>
              <button onClick={addRow} className="text-xs text-primary hover:underline font-medium">+ Add Row</button>
            </div>

            <div className="divide-y divide-gray-100">
              {lineItems.map((row, i) => {
                const isFixedFee = i === 0 && consultationFeeFixed && !billHasConsultation
                return (
                  <div key={i} className={`flex items-center gap-3 px-5 py-3 ${isFixedFee ? 'bg-blue-50/50' : ''}`}>
                    <input aria-label={`Service, line ${i + 1}`}
                      value={row.description}
                      onChange={e => updateRow(i, 'description', e.target.value)}
                      readOnly={isFixedFee}
                      placeholder="Service description"
                      className={`flex-1 border rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 ${isFixedFee ? 'border-blue-200 bg-blue-50 text-blue-800 cursor-default' : 'border-gray-300'}`}
                    />
                    <div className="relative w-32">
                      <span className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400 text-sm">₹</span>
                      <input aria-label={`Amount, line ${i + 1}`}
                        value={row.amount}
                        onChange={e => updateRow(i, 'amount', e.target.value)}
                        readOnly={isFixedFee}
                        placeholder="0.00"
                        type="number"
                        min="0"
                        className={`w-full pl-6 pr-3 py-2 border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 ${isFixedFee ? 'border-blue-200 bg-blue-50 text-blue-800 font-semibold cursor-default' : 'border-gray-300'}`}
                      />
                    </div>
                    {isFixedFee ? (
                      <span title="Set by doctor's profile" className="text-blue-400 text-xs select-none w-4">🔒</span>
                    ) : lineItems.length > 1 ? (
                      <button aria-label={`Remove line ${i + 1}`} onClick={() => removeRow(i)} className="text-gray-400 hover:text-red-500">
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                        </svg>
                      </button>
                    ) : <span className="w-4" />}
                  </div>
                )
              })}
            </div>

            {/* Summary */}
            <div className="px-5 py-4 bg-gray-50 border-t border-gray-200 space-y-2">
              <SumRow label="Subtotal" value={`₹${subtotal.toFixed(2)}`} />
              <div className="flex items-center justify-between">
                <label htmlFor="billing-discount" className="text-sm text-gray-500">Discount (₹)</label>
                <input id="billing-discount" value={discount} onChange={e => setDiscount(e.target.value)} type="number" min="0"
                  className="w-28 text-right border border-gray-300 rounded-lg px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30" />
              </div>
              <p className="text-xs text-gray-400">GST is worked out per line from the service tariff when the charges are added.</p>
              <div className="flex items-center justify-between pt-2 border-t border-gray-200">
                <span className="font-semibold text-gray-900">Total</span>
                <span className="text-xl font-bold text-primary">₹{total.toFixed(2)}</span>
              </div>
            </div>
          </div>

          {createError && (
            <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              {(createError as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? 'Could not add the charges.'}
            </div>
          )}
          <button
            onClick={() => createInvoice()}
            disabled={creating || lineItems.every(li => !li.amount)}
            className="w-full bg-primary text-white py-3 rounded-lg text-sm font-medium hover:bg-primary/90 disabled:opacity-50"
          >
            {creating ? 'Creating Invoice…' : 'Generate Invoice & Proceed to Payment'}
          </button>
        </>
      )}

      {/* Payment confirmation */}
      {step === 'confirm' && invoice && (
        <div className="space-y-5">
          <div className="bg-white rounded-xl border border-gray-200 p-5 space-y-3">
            <h2 className="font-semibold text-gray-900">Invoice Summary</h2>
            <div className="space-y-1">
              {invoice.line_items?.map((li: any, i: number) => (
                <SumRow key={i} label={li.batch ? `${li.description} (batch ${li.batch}, exp ${li.expiry || '-'})` : li.description} value={`₹${parseFloat(li.amount).toFixed(2)}`} />
              ))}
            </div>
            <div className="pt-2 border-t border-gray-100 space-y-1">
              <SumRow label="Discount" value={`-₹${Number(invoice.discount).toFixed(2)}`} />
              <SumRow label="GST" value={`₹${Number(invoice.tax).toFixed(2)}`} />
              <SumRow label="Bill total" value={`₹${Number(invoice.total).toFixed(2)}`} />
              {Number(invoice.paid_amount) > 0 && (
                <SumRow label="Paid so far" value={`-₹${Number(invoice.paid_amount).toFixed(2)}`} />
              )}
              <div className="flex items-center justify-between pt-1">
                <span className="font-bold text-gray-900">Balance Due</span>
                <span className="text-2xl font-black text-primary">₹{Number(invoice.balance ?? invoice.total).toFixed(2)}</span>
              </div>
            </div>
          </div>

          <div className="bg-white rounded-xl border border-gray-200 p-5">
            <h3 className="font-semibold text-gray-900 mb-3">Payment Method</h3>
            <div className="grid grid-cols-3 gap-3">
              {PAYMENT_METHODS.map(pm => (
                <button
                  key={pm.value}
                  onClick={() => setPaymentMethod(pm.value)}
                  className={`flex flex-col items-center py-4 rounded-xl border-2 transition-colors ${
                    paymentMethod === pm.value
                      ? 'border-primary bg-primary/5 text-primary'
                      : 'border-gray-200 text-gray-600 hover:border-primary/30'
                  }`}
                >
                  <span className="text-2xl mb-1">{pm.icon}</span>
                  <span className="text-xs font-medium">{pm.label}</span>
                </button>
              ))}
            </div>
          </div>

          {/* Razorpay sync — shown only when Razorpay order exists and payment may have been missed */}
          {invoice.razorpay_order_id && (
            <div className="bg-amber-50 border border-amber-200 rounded-xl p-4">
              {syncing ? (
                <p className="text-xs text-amber-800 font-medium">Checking Razorpay for payment…</p>
              ) : syncError ? (
                <>
                  <p className="text-xs text-amber-800 font-medium mb-1">Payment not confirmed on Razorpay yet.</p>
                  <p className="text-xs text-red-600 mb-2">
                    {(syncError as any)?.response?.data?.detail ?? 'No captured payment found.'}
                  </p>
                  <button
                    onClick={() => { resetSync(); syncPayment() }}
                    className="text-xs bg-amber-600 text-white px-3 py-1.5 rounded-lg hover:bg-amber-700 font-medium"
                  >
                    Retry Sync
                  </button>
                </>
              ) : (
                <p className="text-xs text-amber-800 font-medium">Checking Razorpay for payment…</p>
              )}
            </div>
          )}

          {payError && <PaymentRefused error={payError} />}

          <div className="flex gap-3">
            <button onClick={() => { resetPayment(); setStep('build') }}
              className="border border-gray-300 text-gray-700 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
              Back
            </button>
            <button onClick={() => processPayment()} disabled={paying}
              className="flex-1 bg-green-600 text-white py-2.5 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-60">
              {paying ? 'Processing…' : `Confirm Payment — ₹${Number(invoice.balance ?? invoice.total).toFixed(2)}`}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

function PaymentRefused({ error }: { error: Error }) {
  const { response } = error as { response?: { status: number; data?: unknown } }
  const answered = !!response && !fromProxy(response)
  const reason = serverMessage(error, 'The payment was not recorded.')
  return (
    <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
      {/* Without an answer the payment may have been saved, so it must not be collected again blindly. */}
      {answered ? reason : 'HMS did not answer, so the payment may or may not be recorded. Reload this page and check the balance before collecting again.'}
      {/cash shift/i.test(reason) && <> <Link to="/cash-shift" className="font-medium underline">Open cash shift</Link></>}
    </div>
  )
}

function SumRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between text-sm">
      <span className="text-gray-500">{label}</span>
      <span className="font-medium text-gray-900">{value}</span>
    </div>
  )
}
