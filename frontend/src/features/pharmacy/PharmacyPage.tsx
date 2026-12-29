/**
 * Pharmacy Queue Page
 *
 * Shows patients dispatched to pharmacy.
 * Pharmacist can Dispense (opens billing modal) or Cancel any active order (asks for a reason first).
 */
import { useCallback, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { pharmacyService } from '@/services/pharmacyService'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import LoadMore from '@/components/shared/LoadMore'
import { useWorklist } from '@/hooks/useWorklist'
import CancelOrderDialog from './CancelOrderDialog'
import PharmacyDispenseModal from './PharmacyDispenseModal'
import { errorMessage } from './errorMessage'
import type { PharmacyQueueItem } from '@/types/common'
import ClinicalAlertBanner from '@/components/shared/ClinicalAlertBanner'
import ListState from '@/components/shared/ListState'
import { PatientIdentityLine } from '@/components/shared/PatientHeader'

function isToday(timestamp: string): boolean {
  const d = new Date(timestamp)
  const now = new Date()
  return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()
}

export default function PharmacyPage() {
  const qc = useQueryClient()
  const [dispenseItem, setDispenseItem] = useState<PharmacyQueueItem | null>(null)
  const [cancelItem, setCancelItem] = useState<PharmacyQueueItem | null>(null)

  const worklist = useWorklist(['pharmacy'], pharmacyService.list, { refetchInterval: 30_000 })
  const { items, refetch } = worklist

  const refreshSoon = useRefreshSoon(refetch)
  useWebSocket('pharmacy:update', refreshSoon)
  useWebSocket('visit:update', refreshSoon)

  const cancelOrder = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) => pharmacyService.updateStatus(id, 'cancelled', reason),
    onSuccess: () => setCancelItem(null),
    onSettled: () => qc.invalidateQueries({ queryKey: ['pharmacy'] }),
  })

  const handleDispense = useCallback((item: PharmacyQueueItem) => {
    setDispenseItem(item)
  }, [])

  const { reset: resetCancel } = cancelOrder
  const handleCancel = useCallback((item: PharmacyQueueItem) => {
    resetCancel()
    setCancelItem(item)
  }, [resetCancel])

  const handleModalDone = useCallback(() => {
    setDispenseItem(null)
    qc.invalidateQueries({ queryKey: ['pharmacy'] })
  }, [qc])

  const active = items.filter((i: PharmacyQueueItem) => i.status !== 'dispensed' && i.status !== 'cancelled')
  // "Load older orders" and a tablet left open overnight can bring earlier days; only today's dispensed orders belong in "dispensed today".
  const dispensed = items.filter((i: PharmacyQueueItem) => i.status === 'dispensed' && isToday(i.updated_at))

  return (
    <div className="p-6 space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-gray-900">Pharmacy Queue</h1>
        <p className="text-sm text-gray-500 mt-0.5">
          {active.length} active · {dispensed.length} dispensed today
        </p>
      </div>

      {/* Active orders */}
      <ListState list={worklist} isEmpty={active.length === 0} empty={
        <div className="bg-white rounded-xl border border-gray-200 p-10 text-center text-gray-400">
          No pending pharmacy orders
        </div>
      }>
        <div className="space-y-3">
          {active.map((item: PharmacyQueueItem) => <PharmacyCard key={item.id} item={item} onCancel={handleCancel} onDispense={handleDispense} />)}
        </div>
      </ListState>

      <LoadMore list={worklist} label="Load older orders" />

      {/* Dispensed (collapsed) */}
      {dispensed.length > 0 && (
        <details className="group">
          <summary className="cursor-pointer text-sm text-gray-500 hover:text-gray-700 list-none flex items-center gap-1">
            <svg className="w-4 h-4 transition-transform group-open:rotate-90" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
            </svg>
            {dispensed.length} dispensed orders today
          </summary>
          <div className="mt-2 space-y-2">
            {dispensed.map((item: PharmacyQueueItem) => <PharmacyCard key={item.id} item={item} onCancel={handleCancel} onDispense={handleDispense} />)}
          </div>
        </details>
      )}

      {cancelItem && (
        <CancelOrderDialog
          patientName={cancelItem.patient_name}
          isSubmitting={cancelOrder.isPending}
          errorMessage={cancelOrder.isError ? errorMessage(cancelOrder.error, 'Unable to cancel the order') : undefined}
          onKeep={() => setCancelItem(null)}
          onConfirm={reason => cancelOrder.mutate({ id: cancelItem.id, reason })}
        />
      )}

      {dispenseItem && (
        <PharmacyDispenseModal
          item={dispenseItem}
          onClose={() => setDispenseItem(null)}
          onDone={handleModalDone}
        />
      )}
    </div>
  )
}

function PharmacyCard({
  item,
  onCancel,
  onDispense,
}: {
  item: PharmacyQueueItem
  onCancel: (item: PharmacyQueueItem) => void
  onDispense: (item: PharmacyQueueItem) => void
}) {
  const partGiven = item.status === 'partially_dispensed'
  const isActionable = item.status !== 'dispensed' && item.status !== 'cancelled'

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-5">
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1">
          <div className="flex items-center gap-2 mb-1">
            <p className="font-semibold text-gray-900">{item.patient_name || 'Patient'}</p>
            {partGiven && <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">Part dispensed</span>}
          </div>
          <PatientIdentityLine patient={item} className="mb-1" />
          <ClinicalAlertBanner patientId={item.patient_id} />
          <p className="text-xs text-gray-400">{new Date(item.updated_at).toLocaleTimeString()}</p>
          {item.hold_expires_at && new Date(item.hold_expires_at) > new Date() && <p className="mt-1 text-xs text-amber-800">Stock held until {new Date(item.hold_expires_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</p>}
          {item.status === 'dispensed' && item.notes && <p className="mt-1 text-xs text-gray-600">{item.notes}</p>}

          {item.medicines && item.medicines.length > 0 && (
            <div className="mt-3">
              <p className="text-xs font-medium text-gray-500 mb-1.5">Medicines:</p>
              <div className="space-y-1">
                {item.medicines.map((m, i) => (
                  <div key={i} className="flex items-center gap-2 text-sm">
                    <span className="w-1.5 h-1.5 rounded-full bg-gray-400 shrink-0" />
                    <span className="font-medium text-gray-800">{m.medicine ?? m.name}</span>
                    {m.dose && <span className="text-gray-500">{m.dose}</span>}
                    {m.frequency && <span className="text-gray-400 text-xs">— {m.frequency}</span>}
                    {m.duration && <span className="text-gray-400 text-xs">× {m.duration}</span>}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {isActionable && (
          <div className="flex flex-col gap-2 shrink-0">
            <button
              onClick={() => onDispense(item)}
              className="px-4 py-2 bg-green-600 hover:bg-green-700 text-white rounded-lg text-sm font-medium disabled:opacity-50"
            >
              {item.status === 'dispensing' ? 'Continue' : partGiven ? 'Give the rest' : 'Dispense'}
            </button>
            {!partGiven && <button
              onClick={() => onCancel(item)}
              className="px-4 py-2 bg-white hover:bg-red-50 text-red-600 border border-red-300 rounded-lg text-sm font-medium disabled:opacity-50"
            >
              Cancel
            </button>}
          </div>
        )}
      </div>
    </div>
  )
}
