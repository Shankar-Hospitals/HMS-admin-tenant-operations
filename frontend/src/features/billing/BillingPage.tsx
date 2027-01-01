/**
 * Billing Screen
 *
 * Route: /billing (dues and search, BillingHome), /billing?visitId=<uuid>[&invoiceId=<uuid>] and
 * /billing?visitId=<uuid>&view=statement (VisitStatementView)
 * - Shows consultation + prescription details
 * - Adds charges from the price list (ChargesForm, HMS-R043) to the visit's one open bill (A-14); GST is computed per line on the server
 * - Processes payment (cash / UPI / card), in parts when the patient splits it
 * - Discount, cancel and return of money on the bill (BillActions, HMS-R042)
 * - Closes the visit
 */
import { useState, useEffect } from 'react'
import { Link, useSearchParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { serverMessage } from '@/lib/serverMessage'
import { visitService } from '@/services/visitService'
import { billingService } from '@/services/clinicalService'
import type { Invoice } from '@/types/common'
import { useAuthStore } from '@/features/auth/authStore'
import BillingHome from './BillingHome'
import { ProceduresToBill } from '@/features/procedures/ProcedurePanels'
import LabTestsToBill from '@/features/lab/LabTestsToBill'
import PatientPackages from './PatientPackages'
import OpinionDesk from '@/features/opinions/OpinionDesk'
import PatientHeader from '@/components/shared/PatientHeader'
import StatusBadge from '@/components/shared/StatusBadge'
import PageHeader from '@/components/shared/PageHeader'
import FormField from '@/components/shared/FormField'
import BillActions from './BillActions'
import BillHistory from './BillHistory'
import ChargesForm from './ChargesForm'
import VisitStatementView from './VisitStatementView'
import { billName, noAnswer, rupees } from './money'

const PAYMENT_METHODS = [
  { value: 'cash', label: 'Cash', icon: '💵' },
  { value: 'upi', label: 'UPI', icon: '📱' },
  { value: 'card', label: 'Card', icon: '💳' },
  // Insurance comes back with claims (HMS-R052).
]

export default function BillingPage() {
  const [params] = useSearchParams()
  const visitId = params.get('visitId') ?? ''
  if (!visitId) return <BillingHome />
  if (params.get('view') === 'statement') return <VisitStatementView visitId={visitId} />
  // A new visit or bill starts from a clean form.
  return <VisitBilling key={`${visitId}/${params.get('invoiceId') ?? ''}`} visitId={visitId} />
}

type Step = 'build' | 'confirm' | 'paid' | 'closed'

const stepOf = (bill: Invoice): Step =>
  bill.status === 'paid' ? 'paid' : bill.status === 'cancelled' || bill.status === 'refunded' ? 'closed' : 'confirm'

function VisitBilling({ visitId }: { visitId: string }) {
  const [params] = useSearchParams()
  const invoiceId = params.get('invoiceId') ?? ''
  const invoiceSource = params.get('source') ?? ''
  const returnTo = params.get('returnTo') ?? ''
  const navigate = useNavigate()
  const qc = useQueryClient()

  const [paymentMethod, setPaymentMethod] = useState('cash')
  const [invoice, setInvoice] = useState<Invoice | null>(null)
  const [step, setStep] = useState<Step>('build')
  const [amount, setAmount] = useState('')      // empty: the whole balance
  const [reference, setReference] = useState('')
  const [received, setReceived] = useState('')

  const { data: visit } = useQuery({
    queryKey: ['visit', visitId],
    queryFn: () => visitService.get(visitId),
  })

  const { data: visitInvoices } = useQuery({
    queryKey: ['billing', visitId],
    queryFn: () => billingService.listByVisit(visitId),
  })

  // A-14: one open bill per visit. New charges are added to it, so a consultation fee it already has is not offered.
  const { data: openBill } = useQuery({
    queryKey: ['billing', 'open', visitId],
    queryFn: () => billingService.getOpenBill(visitId),
    enabled: !invoiceSource,
    retry: false,
  })
  useEffect(() => {
    if (!invoiceSource || invoice) return
    // A-14: consultation charges are lines on the visit's consolidated bill (source 'visit'); lab charges too before HMS-R070,
    // or on its lab bill (HMS-R070)
    const existingInvoice = visitInvoices?.find(item => item.source === invoiceSource)
      ?? visitInvoices?.find(item => ['visit', 'visit_lab'].includes(item.source ?? '') && !['cancelled', 'refunded'].includes(item.status)
        && !!item.line_items?.some(line => line.source === invoiceSource))
    if (!existingInvoice) return
    setInvoice(existingInvoice)
    setStep(stepOf(existingInvoice))
  }, [invoice, invoiceSource, visitInvoices])

  // HMS-R009: opened from the billing home, straight at that bill
  const chosen = invoiceId ? visitInvoices?.find(item => item.id === invoiceId) : undefined
  useEffect(() => {
    if (!chosen) return
    setInvoice(chosen)
    setStep(stepOf(chosen))
  // Once: a later refresh must not take the cashier back to this step.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chosen?.id])

  const balance = Number(invoice?.balance ?? invoice?.total ?? 0)
  const payingNow = amount === '' ? balance : Number(amount)
  const amountWrong = !(payingNow > 0 && payingNow <= balance)

  // After a discount, a cancellation, a refund, or a payment refused because someone else took one.
  const reload = async () => {
    const id = invoice!.id
    qc.invalidateQueries({ queryKey: ['billing'] })
    const fresh = (await billingService.listByVisit(visitId)).find(item => item.id === id)
    if (!fresh) return
    if (Number(fresh.paid_amount) !== Number(invoice!.paid_amount)) setAmount('')
    setInvoice(fresh)
    setStep(stepOf(fresh))
  }

  const { mutate: processPayment, isPending: paying, error: payError, reset: resetPayment } = useMutation({
    // What is paid comes with the click. Read from the page here, it can still be that of the render before.
    mutationFn: ({ bill, ...payment }: { bill: Invoice; amount: number; whole: boolean; method: string; reference: string }) => billingService.pay(bill.id, {
      payment_method: payment.method,
      ...(!payment.whole && { amount: payment.amount }),
      ...(payment.method !== 'cash' && payment.reference && { transaction_reference: payment.reference }),
      expected_paid: Number(bill.paid_amount),
    }),
    onSuccess: (paid, payment) => {
      setReceived(`${rupees(payment.amount)} received by ${PAYMENT_METHODS.find(m => m.value === payment.method)?.label}.`)
      setInvoice(paid)
      setStep(stepOf(paid))
      setAmount('')
      setReference('')
      qc.invalidateQueries({ queryKey: ['billing'] })
      qc.invalidateQueries({ queryKey: ['visits'] })
    },
    // 409: someone else took or returned money meanwhile, so show the bill as it is now.
    onError: error => { if ((error as { response?: { status?: number } }).response?.status === 409) void reload() },
  })

  const { mutate: syncPayment, isPending: syncing, error: syncError, reset: resetSync } = useMutation({
    mutationFn: (bill: Invoice) => billingService.syncPayment(bill.id),
    onSuccess: (paid) => {
      setInvoice(paid)
      setStep(stepOf(paid))
      qc.invalidateQueries({ queryKey: ['billing'] })
      qc.invalidateQueries({ queryKey: ['visits'] })
    },
  })

  // HMS-R044: pay any bill online, in the account of its department
  const paysOnline = useAuthStore(state => state.hasFeature('razorpay'))
  const kiosk = useMutation({
    mutationFn: (bill: Invoice) => billingService.resendPos(bill.id),
    onSuccess: bill => { resetSync(); setInvoice(bill) },
  })
  const others = visitInvoices?.filter(item => item.id !== invoice?.id && item.id !== (step === 'build' ? openBill?.id : '')
    && Number(item.balance) > 0 && !['cancelled', 'refunded'].includes(item.status)) ?? []

  // Auto-sync when confirm step opens and invoice was created via Razorpay (POS kiosk)
  useEffect(() => {
    if (step === 'confirm' && invoice?.razorpay_order_id && invoice?.status === 'draft') {
      syncPayment(invoice)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, invoice?.id])

  return (
    <div className="p-6 max-w-3xl space-y-6">
      <div className="flex items-center justify-between">
        <div className="min-w-0 space-y-2">
          <PageHeader title="Billing" />
          {visit && <PatientHeader patient={visit} as="h2" />}
        </div>
        {(step === 'paid' || step === 'closed') && (
          <button onClick={() => navigate(returnTo === 'queue' ? '/queue' : '/billing')}
            className="bg-green-600 text-white px-4 py-2 rounded-lg text-sm font-medium hover:bg-green-700">
            {returnTo === 'queue' ? 'Back to Queue' : 'New Billing'}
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
              : (invoice.payment_method === 'package' || invoice.payment_method === 'card') ? <span className="font-semibold">{invoice.payment_method === 'package' ? 'Part of a check-up package' : 'Free with the health card'}: nothing to pay</span>
              : <>₹{invoice.total.toFixed(2)} paid</>
            }
          </p>
          <p className="text-xs text-green-600">
            {returnTo === 'queue'
              ? 'Patient added to nurse queue.'
              : 'Visit closed. Patient discharge complete.'}
          </p>
        </div>
      )}

      {step === 'closed' && invoice && (
        <div className="rounded-xl border border-gray-200 bg-gray-50 p-5 text-sm text-gray-700">
          <StatusBadge kind="bill" status={invoice.status} />
          <p className="mt-2">{invoice.status === 'cancelled'
            ? <>This bill was cancelled. {invoice.cancel_reason && <>Reason: {invoice.cancel_reason}</>}</>
            : <>Closed with a refund of {rupees(invoice.refunded_amount ?? 0)}. Nothing is owed on this bill.</>}</p>
        </div>
      )}

      {(step === 'paid' || step === 'closed') && invoice && <BillSummary invoice={invoice} />}

      <LabTestsToBill visitId={visitId} />
      {visit?.patient_id && <PatientPackages patientId={visit.patient_id} />}
      {step === 'build' && <ProceduresToBill visitId={visitId} />}
      {step === 'build' && <OpinionDesk visitId={visitId} />}

      {/* Building invoice */}
      {step === 'build' && (
        <>
          {openBill && (
            <div className="bg-white rounded-xl border border-gray-200 p-5 space-y-2">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-gray-700">Already on this visit&apos;s bill</h2>
                <StatusBadge kind="bill" status={openBill.status} />
              </div>
              {openBill.line_items?.map((li, i) => (
                <SumRow key={i} label={li.service_code ? `${li.description} (${li.service_code})` : li.description} value={`₹${Number(li.amount).toFixed(2)}`} />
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
          {visit && openBill !== undefined && (
            <ChargesForm visit={visit} openBill={invoice?.source === 'visit' ? invoice : openBill}
              onAdded={bill => { setInvoice(bill); setStep('confirm'); qc.invalidateQueries({ queryKey: ['billing'] }) }} />
          )}
        </>
      )}

      {/* Payment confirmation */}
      {step === 'confirm' && invoice && (
        <div className="space-y-5">
          {received && <p role="status" className="rounded-lg border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-800">{received} Collect the rest below, in the same way or another.</p>}
          <BillSummary invoice={invoice} />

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
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <FormField label="Amount received now (₹)" error={amount !== '' && amountWrong ? `Enter an amount up to ${rupees(balance)}.` : undefined}>
                <input type="number" min="0" step="0.01" inputMode="decimal" value={amount} placeholder={balance.toFixed(2)} onChange={e => setAmount(e.target.value)}
                  className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
              </FormField>
              {paymentMethod !== 'cash' && (
                <FormField label="Reference number (optional)">
                  <input value={reference} maxLength={100} autoComplete="off" onChange={e => setReference(e.target.value)}
                    className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
                </FormField>
              )}
            </div>
            <p className="mt-2 text-xs text-gray-600">To split the payment, enter the first part, confirm it, then take the rest another way.</p>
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
                    onClick={() => { resetSync(); syncPayment(invoice) }}
                    className="text-xs bg-amber-600 text-white px-3 py-1.5 rounded-lg hover:bg-amber-700 font-medium"
                  >
                    Retry Sync
                  </button>
                </>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-medium text-amber-900">
                  <p>An online payment is open for this bill.</p>
                  <button type="button" onClick={() => syncPayment(invoice)} className="rounded-lg border border-amber-700 px-3 py-1.5">Check for the payment</button>
                </div>
              )}
            </div>
          )}
          {paysOnline && !invoice.source?.startsWith('pharmacy') && (
            <div className="space-y-2">
              <button type="button" disabled={kiosk.isPending} onClick={() => kiosk.mutate(invoice)}
                className="rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50">
                {kiosk.isPending ? 'Sending…' : `Take ${rupees(balance)} on the payment screen`}
              </button>
              {kiosk.isSuccess && <p role="status" className="text-sm text-green-800">Sent. The patient can pay on the payment screen now.</p>}
              {kiosk.error && <p role="alert" className="text-sm text-red-700">{serverMessage(kiosk.error, 'The payment screen was not reached.')}</p>}
            </div>
          )}

          {payError && <PaymentRefused error={payError} />}

          <div className="flex gap-3">
            <button onClick={() => { resetPayment(); setReceived(''); setStep('build') }}
              className="border border-gray-300 text-gray-700 px-5 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
              Back
            </button>
            <button onClick={() => processPayment({ bill: invoice, amount: payingNow, whole: amount === '', method: paymentMethod, reference: reference.trim() })} disabled={paying || amountWrong}
              className="flex-1 bg-green-600 text-white py-2.5 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-60">
              {paying ? 'Processing…' : `Confirm Payment — ₹${(amountWrong ? balance : payingNow).toFixed(2)}`}
            </button>
          </div>
        </div>
      )}

      {others.length > 0 && (
        <section aria-label="Other bills of this visit" className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          <p>This visit has {others.length === 1 ? 'another bill' : 'other bills'} to pay.</p>
          {others.map(item => (
            <Link key={item.id} to={`/billing?visitId=${visitId}&invoiceId=${item.id}`} className="block font-medium underline">{billName(item.source)}: {rupees(item.balance)}</Link>
          ))}
        </section>
      )}

      {step !== 'build' && invoice && <BillActions invoice={invoice} onChanged={reload} />}
      {step !== 'build' && invoice && <BillHistory invoice={invoice} />}
      <Link to={`/billing?visitId=${visitId}&view=statement`} className="inline-block text-sm font-medium text-primary hover:underline">Statement of the whole visit</Link>
    </div>
  )
}

function BillSummary({ invoice }: { invoice: Invoice }) {
  const returned = Number(invoice.refunded_amount ?? 0)
  return (
    <div className="bg-white rounded-xl border border-gray-200 p-5 space-y-3">
      <h2 className="font-semibold text-gray-900">Invoice Summary</h2>
      {billName(invoice.source) !== 'Hospital bill' && <p className="text-sm text-gray-700">{billName(invoice.source)}</p>}
      <div className="space-y-1">
        {invoice.line_items?.map((li: any, i: number) => (
          <SumRow key={i} label={li.batch ? `${li.description} (batch ${li.batch}, exp ${li.expiry || '-'})` : li.service_code ? `${li.description} (${li.service_code})` : li.description} value={`₹${parseFloat(li.amount).toFixed(2)}`} />
        ))}
      </div>
      <div className="pt-2 border-t border-gray-100 space-y-1">
        <SumRow label="Discount" value={`-₹${Number(invoice.discount).toFixed(2)}`} />
        <SumRow label="GST" value={`₹${Number(invoice.tax).toFixed(2)}`} />
        <SumRow label="Bill total" value={`₹${Number(invoice.total).toFixed(2)}`} />
        {Number(invoice.paid_amount) > 0 && (
          <SumRow label="Paid so far" value={`-₹${Number(invoice.paid_amount).toFixed(2)}`} />
        )}
        {returned > 0 && <SumRow label="Refund" value={`₹${returned.toFixed(2)}`} />}
        {stepOf(invoice) === 'confirm' && (
          <div className="flex items-center justify-between pt-1">
            <span className="font-bold text-gray-900">Balance Due</span>
            <span className="text-2xl font-black text-primary">₹{Number(invoice.balance ?? invoice.total).toFixed(2)}</span>
          </div>
        )}
      </div>
    </div>
  )
}

function PaymentRefused({ error }: { error: Error }) {
  const reason = serverMessage(error, 'The payment was not recorded.')
  return (
    <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
      {/* Without an answer the payment may have been saved, so it must not be collected again blindly. */}
      {!noAnswer(error) ? reason : 'HMS did not answer, so the payment may or may not be recorded. Reload this page and check the balance before collecting again.'}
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
