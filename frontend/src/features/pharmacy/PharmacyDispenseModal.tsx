import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, CheckCircle2, ClipboardList, CreditCard, X } from 'lucide-react'
import { pharmacyService, type CurrentDispense, type PharmacyDispenseItem } from '@/services/pharmacyService'
import type { PharmacyQueueItem } from '@/types/common'
import CancelOrderDialog from './CancelOrderDialog'
import DispenseLines from './DispenseLines'
import { lineProblem, owed, suggestedChoice, type LineChoice } from './supplyPlan'
import { errorMessage } from './errorMessage'
import PatientHeader from '@/components/shared/PatientHeader'
import { statusText } from '@/lib/statuses'
import Dialog from '@/components/shared/Dialog'

interface Props {
  item: PharmacyQueueItem
  onClose: () => void
  onDone: () => void
}

function dispenseMessage(status: string, lines: PharmacyDispenseItem[]): string {
  const rest = lines.filter(line => owed(line) > 0).map(line => `${line.prescribed_name_snapshot} ${owed(line)}`)
  const still = rest.length > 0 ? ` Still owed: ${rest.join(', ')}.` : ''
  switch (status) {
    case 'CONFIRMED': return `Dispense confirmed. Stock and ledger updated.${still}`
    case 'CANCELLED': return 'Dispense cancelled. Held stock is released.'
    case 'OUTSIDE_FULFILLED': return `Recorded as bought outside. There is no hospital bill.${still}`
    case 'READY_FOR_BILLING': case 'PARTIALLY_FULFILLED': return `Ready for billing. Stock is unchanged until confirmed payment.${still}`
    default: return `${statusText('dispense', status)}. Stock is unchanged until confirmed payment.`
  }
}

export default function PharmacyDispenseModal({ item, onClose, onDone }: Props) {
  const qc = useQueryClient()
  const [chosenLocationId, setChosenLocationId] = useState('')
  const [confirmingCancel, setConfirmingCancel] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [paymentMethod, setPaymentMethod] = useState<'cash' | 'online'>('cash')
  const [edited, setEdited] = useState<Record<string, LineChoice>>({})
  // The server knows how far the order got, so a closed window reopens at the same step.
  const currentKey = ['pharmacy-current-dispense', item.id]
  const currentQuery = useQuery({
    queryKey: currentKey,
    queryFn: () => pharmacyService.currentDispense(item.id),
    gcTime: 0,
    refetchOnWindowFocus: false,
  })
  const dispense = currentQuery.data?.dispense ?? null
  const invoice = currentQuery.data?.invoice ?? null
  const setCurrent = (change: Partial<CurrentDispense>) => qc.setQueryData<CurrentDispense>(currentKey,
    current => ({ dispense: null, invoice: null, ...current, ...change }))
  const locationsQuery = useQuery({ queryKey: ['pharmacy-dispense-locations'], queryFn: pharmacyService.locations })
  const locations = locationsQuery.data ?? []
  // With a single pharmacy there is nothing to choose.
  const location = locations.length === 1 ? locations[0] : locations.find(option => option.id === chosenLocationId)
  const locationId = dispense?.pharmacy_location_id ?? location?.id ?? ''
  const facilityId = dispense?.facility_id ?? location?.facility_id ?? ''
  const itemsQuery = useQuery({
    queryKey: ['pharmacy-dispense-items', dispense?.id, facilityId],
    queryFn: () => pharmacyService.listDispenseItems(dispense?.id ?? '', facilityId),
    enabled: Boolean(dispense?.id && facilityId),
  })

  const startMutation = useMutation({
    mutationFn: async () => {
      await pharmacyService.startDispense(item.id, { facility_id: facilityId, pharmacy_location_id: locationId })
      const current = await pharmacyService.currentDispense(item.id)
      if (current.dispense?.status !== 'DRAFT') return current
      return { ...current, dispense: await pharmacyService.validateDispense(current.dispense.id, facilityId) }
    },
    onSuccess: result => {
      setError(null)
      setCurrent(result)
      qc.invalidateQueries({ queryKey: ['pharmacy'] })
    },
    onError: value => {
      setError(errorMessage(value, 'Unable to start dispensing'))
      void currentQuery.refetch()     // it may have been started before the failure
    },
  })

  const lines = itemsQuery.data ?? []
  const choosing = dispense?.status === 'VALIDATED'
  const choices = Object.fromEntries(lines.map(line => [line.id, edited[line.id] ?? suggestedChoice(line)]))
  const canPrepare = lines.length > 0 && lines.every(line => !lineProblem(line, choices[line.id]))
    && lines.some(line => Number(choices[line.id].give) > 0 || Number(choices[line.id].outside) > 0)

  const prepareMutation = useMutation({
    mutationFn: async () => {
      if (!dispense?.id) throw new Error('Start the dispense first')
      if (dispense.status === 'DRAFT') return pharmacyService.validateDispense(dispense.id, facilityId)
      // An order left between two steps by an earlier version of this window.
      if (dispense.status === 'RESERVED') return pharmacyService.fulfillInternally(dispense.id, facilityId, false)
      return pharmacyService.prepare(dispense.id, facilityId, lines.map(line => ({
        dispense_item_id: line.id, give: choices[line.id].give || '0', outside: choices[line.id].outside || '0',
      })))
    },
    onSuccess: result => {
      setCurrent({ dispense: result })
      setError(null)
      setEdited({})
      void itemsQuery.refetch()
      void currentQuery.refetch()     // brings the hold time
      qc.invalidateQueries({ queryKey: ['pharmacy'] })
    },
    onError: value => {
      setError(errorMessage(value, 'Unable to prepare fulfillment'))
      // Someone else may have taken the stock or moved the order on: carry on from where the server is.
      void currentQuery.refetch()
      void itemsQuery.refetch()
    },
  })

  const substituteMutation = useMutation({
    mutationFn: ({ line, productId, reason }: { line: PharmacyDispenseItem; productId: string; reason: string }) =>
      pharmacyService.substitute(dispense?.id ?? '', facilityId, { dispense_item_id: line.id, dispensed_medicine_product_id: productId, substitution_reason: reason }),
    onSuccess: (_result, { line }) => {
      setError(null)
      setEdited(({ [line.id]: _old, ...others }) => others)     // the other medicine has its own stock
      void itemsQuery.refetch()
    },
    onError: value => setError(errorMessage(value, 'Unable to replace the medicine')),
  })

  const billMutation = useMutation({
    mutationFn: () => {
      if (!dispense?.id) throw new Error('Start the dispense first')
      return pharmacyService.bill(item.id, { discount: 0, payment_method: paymentMethod })
    },
    onSuccess: result => {
      setError(null)
      setCurrent(result.status === 'paid' && dispense
        ? { invoice: result, dispense: { ...dispense, status: 'CONFIRMED', billing_status: 'AUTHORIZED' } }
        : { invoice: result })
      qc.invalidateQueries({ queryKey: ['pharmacy'] })
    },
    onError: value => {
      setError(errorMessage(value, 'Unable to create pharmacy invoice'))
      void currentQuery.refetch()     // the stock hold may have run out meanwhile
    },
  })

  const verifyMutation = useMutation({
    mutationFn: () => pharmacyService.verifyPayment(item.id),
    onSuccess: result => {
      if (result.success) {
        setCurrent({
          invoice: invoice && { ...invoice, status: 'paid' },
          dispense: dispense && { ...dispense, status: 'CONFIRMED', billing_status: 'AUTHORIZED' },
        })
        qc.invalidateQueries({ queryKey: ['pharmacy'] })
      } else {
        setError(result.reason ?? 'Payment is not captured yet')
      }
    },
    onError: value => setError(errorMessage(value, 'Unable to verify payment')),
  })

  const cancelMutation = useMutation({
    mutationFn: (reason: string) => pharmacyService.cancelDispense(dispense?.id ?? '', facilityId, reason),
    onSuccess: result => {
      setCurrent({ dispense: result, invoice: null })
      setError(null)
      setConfirmingCancel(false)
      qc.invalidateQueries({ queryKey: ['pharmacy'] })
    },
  })

  const holdUntil = currentQuery.data?.hold_expires_at
  const holdNote = !holdUntil || dispense?.status === 'CONFIRMED' || dispense?.status === 'CANCELLED' ? ''
    : invoice?.razorpay_order_id ? 'The stock stays held while the online payment is open.'
      : `The stock is held until ${new Date(holdUntil).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`

  const close = () => {
    if (!startMutation.isPending && !prepareMutation.isPending) onClose()
  }

  return (
    <>
      <Dialog label={`Dispense for ${item.patient_name || 'this patient'}`} onClose={close} overlayClass="z-50 bg-slate-950/50" className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <header className="flex items-start justify-between border-b border-slate-200 px-6 py-5">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.16em] text-teal-700">
              <ClipboardList className="h-4 w-4" aria-hidden="true" /> Prescription fulfillment
            </div>
            <div className="mt-1"><PatientHeader patient={item} as="h2" /></div>
            <p className="mt-1 text-sm text-slate-500">Review the doctor-prescribed items before pharmacy fulfillment.</p>
          </div>
          <button onClick={close} className="rounded-md p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label="Close dispensing workspace" title="Close">
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </header>

        <div className="flex-1 space-y-6 overflow-auto px-6 py-6">
          {currentQuery.isError && (
            <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
              <span>{errorMessage(currentQuery.error, 'Unable to load this order')}</span>
              <button type="button" onClick={() => void currentQuery.refetch()} className="rounded-md border border-rose-300 px-3 py-1.5 font-semibold hover:bg-rose-100">Try again</button>
            </div>
          )}
          {locationsQuery.isError ? (
            <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
              <span>{errorMessage(locationsQuery.error, 'Unable to load pharmacy locations')}</span>
              <button type="button" onClick={() => void locationsQuery.refetch()} className="rounded-md border border-rose-300 px-3 py-1.5 font-semibold hover:bg-rose-100">Try again</button>
            </div>
          ) : locationsQuery.isSuccess && locations.length === 0 && !dispense ? (
            <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">No active pharmacy location is set up. Ask the hospital admin to add one under Pharmacy Setup.</p>
          ) : (
            <label className="block max-w-md text-sm font-medium text-slate-700">Dispense from
              <select value={locationId} onChange={event => setChosenLocationId(event.target.value)} disabled={locationsQuery.isLoading || locations.length === 1 || Boolean(dispense)} className="mt-2 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-teal-600 focus:ring-2 focus:ring-teal-100 disabled:bg-slate-50 disabled:text-slate-700">
                <option value="">{locationsQuery.isLoading ? 'Loading locations…' : 'Select a pharmacy location'}</option>
                {dispense && !locations.some(option => option.id === dispense.pharmacy_location_id) && <option value={dispense.pharmacy_location_id}>Location where this order was started</option>}
                {locations.map(option => <option key={option.id} value={option.id}>{option.location_name} ({option.location_code})</option>)}
              </select>
            </label>
          )}

          {!dispense && item.status === 'partially_dispensed' && <p className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">Part of this order was already given. Start the review to give the rest, or to record that the patient buys it outside.</p>}

          {itemsQuery.isError && (
            <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
              <span>{errorMessage(itemsQuery.error, 'Unable to load the stock for this order')}</span>
              <button type="button" onClick={() => void itemsQuery.refetch()} className="rounded-md border border-rose-300 px-3 py-1.5 font-semibold hover:bg-rose-100">Try again</button>
            </div>
          )}

          {lines.length > 0 ? (
            <DispenseLines lines={lines} medicines={item.medicines} choices={choosing ? choices : undefined}
              onChoose={(id, choice) => setEdited(current => ({ ...current, [id]: choice }))} substituting={substituteMutation.isPending}
              onSubstitute={(line, productId, reason) => substituteMutation.mutate({ line, productId, reason })} />
          ) : (
            <div className="overflow-hidden rounded-lg border border-slate-200">
              <p className="border-b border-slate-200 bg-slate-50 px-4 py-3 text-xs font-semibold uppercase tracking-wide text-slate-500">Prescribed medicine</p>
              {(item.medicines ?? []).length > 0 ? item.medicines?.map((medicine, index) => (
                <div key={`${medicine.medicine ?? medicine.name}-${index}`} className="border-b border-slate-100 px-4 py-4 last:border-0">
                  <p className="font-medium text-slate-900">{medicine.medicine ?? medicine.name}</p><p className="mt-1 text-xs text-slate-500">{medicine.dose} · {medicine.route} · {medicine.frequency} · {medicine.duration}</p>
                </div>
              )) : <p className="px-4 py-8 text-center text-sm text-slate-500">Prescription items will appear after intake validation.</p>}
            </div>
          )}

          {dispense && !choosing && <div className="flex items-center gap-3 rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900"><CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden="true" /><span>{dispenseMessage(dispense.status, lines)}{holdNote && ` ${holdNote}`}</span></div>}
          {dispense && (dispense.status === 'READY_FOR_BILLING' || dispense.status === 'PARTIALLY_FULFILLED') && !invoice && <div className="flex items-center justify-between gap-4 rounded-lg border border-slate-200 bg-white px-4 py-3"><div><p className="text-sm font-semibold text-slate-900">Pharmacy payment</p><p className="text-xs text-slate-500">Only hospital-supplied quantities will be invoiced.</p></div><label className="flex items-center gap-2 text-sm text-slate-700"><CreditCard className="h-4 w-4" aria-hidden="true" /><select value={paymentMethod} onChange={event => setPaymentMethod(event.target.value as 'cash' | 'online')} className="rounded-md border border-slate-300 px-2 py-1.5"><option value="cash">Cash</option><option value="online">Online</option></select></label></div>}
          {invoice && <div className="flex items-center justify-between gap-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"><span>Invoice {invoice.status === 'paid' ? 'paid' : 'awaiting payment'}: ₹{Number(invoice.total).toFixed(2)}</span>{invoice.status !== 'paid' && <button onClick={() => verifyMutation.mutate()} disabled={verifyMutation.isPending} className="rounded-md border border-amber-400 px-3 py-1.5 font-semibold hover:bg-amber-100 disabled:opacity-50">{verifyMutation.isPending ? 'Checking…' : 'Verify payment'}</button>}</div>}
          {error && <div className="flex items-center gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"><AlertCircle className="h-5 w-5 shrink-0" aria-hidden="true" /> {error}</div>}
        </div>

        <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-200 px-6 py-4">
          <button onClick={close} className="rounded-md border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">Close</button>
          {!dispense ? <button onClick={() => startMutation.mutate()} disabled={!location || !currentQuery.isSuccess || startMutation.isPending} className="rounded-md bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-50">{startMutation.isPending ? 'Starting…' : 'Start review'}</button> : dispense.status === 'DRAFT' || dispense.status === 'VALIDATED' ? <button onClick={() => prepareMutation.mutate()} disabled={prepareMutation.isPending || (choosing && (!canPrepare || itemsQuery.isFetching || substituteMutation.isPending))} className="rounded-md bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-50">{prepareMutation.isPending ? 'Preparing stock…' : choosing ? 'Hold stock and continue' : 'Check stock'}</button> : dispense.status === 'RESERVED' || dispense.status === 'READY_FOR_BILLING' || dispense.status === 'PARTIALLY_FULFILLED' ? <><button onClick={() => { cancelMutation.reset(); setConfirmingCancel(true) }} disabled={cancelMutation.isPending || billMutation.isPending || prepareMutation.isPending} className="rounded-md border border-rose-300 px-4 py-2 text-sm font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50">Cancel order</button>{dispense.status === 'RESERVED' ? <button onClick={() => prepareMutation.mutate()} disabled={prepareMutation.isPending} className="rounded-md bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">{prepareMutation.isPending ? 'Preparing…' : 'Continue to billing'}</button> : !invoice ? <button onClick={() => billMutation.mutate()} disabled={billMutation.isPending || !itemsQuery.data} className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50">{billMutation.isPending ? 'Creating invoice…' : 'Create invoice'}</button> : invoice.status === 'paid' ? <button onClick={onDone} className="rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800">Close workspace</button> : <button onClick={() => verifyMutation.mutate()} disabled={verifyMutation.isPending} className="rounded-md bg-amber-600 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-700 disabled:opacity-50">{verifyMutation.isPending ? 'Checking…' : 'Check payment'}</button>}</> : <button onClick={onDone} className="rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800">Close workspace</button>}
        </footer>
      </Dialog>
      {confirmingCancel && (
        <CancelOrderDialog patientName={item.patient_name} isSubmitting={cancelMutation.isPending}
          errorMessage={cancelMutation.isError ? errorMessage(cancelMutation.error, 'Unable to cancel the order') : undefined}
          onKeep={() => setConfirmingCancel(false)} onConfirm={reason => cancelMutation.mutate(reason)} />
      )}
    </>
  )
}
