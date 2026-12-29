import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { patientService } from '@/services/patientService'
import type { UUID, Vitals } from '@/types/common'
import PatientHistoryPanel from './PatientHistoryPanel'
import VitalsSummary from './VitalsSummary'

/** HMS-R035: the open patient's vitals and earlier visits, beside the doctor's notes and the prescription. */
export default function PatientSidebar({ patientId, vitals, children }: { patientId: UUID; vitals?: Vitals | null; children?: ReactNode }) {
  const { data = [], isFetching, isError, refetch } = useQuery({
    queryKey: ['patient-history', patientId],
    queryFn: () => patientService.getHistory(patientId),
  })
  return (
    <div className="w-full md:w-60 lg:w-72 min-w-0 shrink-0 space-y-3">
      {children}
      {vitals && <VitalsSummary vitals={vitals} compact />}
      <section aria-label="Earlier visits" className="space-y-2">
        <h2 className="text-sm font-semibold text-gray-700">Earlier visits</h2>
        {isError
          ? <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
              Earlier visits could not be loaded. <button type="button" onClick={() => { void refetch() }} className="font-medium underline">Try again</button>
            </p>
          : <PatientHistoryPanel history={data} loading={isFetching && data.length === 0} />}
      </section>
    </div>
  )
}
