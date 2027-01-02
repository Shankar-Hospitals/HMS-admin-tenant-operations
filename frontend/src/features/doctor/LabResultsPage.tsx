/**
 * Doctor Lab Results Page
 *
 * Displays verified lab results for visits assigned to the authenticated
 * Doctor only. Uses the authenticated apiClient (JWT + silent refresh) via
 * labService/visitService — never raw fetch(). visit_id is a real backend
 * filter; the server further restricts results to the doctor's own visits.
 */

import { useState, useCallback } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useWebSocket } from '@/hooks/useWebSocket'
import LoadMore from '@/components/shared/LoadMore'
import { useWorklist } from '@/hooks/useWorklist'
import { labService } from '@/services/labService'
import { visitService } from '@/services/visitService'
import type { LabOrder, LabResultFlag, Visit } from '@/types/common'
import { flagLabel } from '@/features/lab/criticalText'
import ListState from '@/components/shared/ListState'
import { localDay } from '@/lib/localDay'
import LabReportButton from '@/components/shared/LabReportButton'
import ListTable from '@/components/shared/ListTable'
import StatusBadge from '@/components/shared/StatusBadge'
import PageHeader from '@/components/shared/PageHeader'

interface ResultEncounter {
  visit: Visit
  latestVerifiedAt?: string
}

interface LabTestDisplay {
  test?: string
  test_id?: string
  test_code?: string
  test_name?: string
  unit?: string
  reference_range?: string
}

interface LabResultDisplay {
  testCode: string
  testName: string
  resultValue: string | null
  unit: string
  referenceRange: string
  criticalFlag: boolean
  flag?: LabResultFlag
  status: string
  verifiedAt?: string
  verifiedBy?: string
}

function formatDate(dateStr: string | undefined): string {
  if (!dateStr) return '—'
  return new Date(dateStr).toLocaleDateString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  })
}

function CriticalBadge({ isCritical, flag }: { isCritical?: boolean; flag?: LabResultFlag }) {
  if (!isCritical) {
    const label = flagLabel(flag)
    return label ? <span className="inline-block px-2 py-1 text-xs font-semibold text-amber-800 bg-amber-50 rounded">{label}</span>
      : <span className="text-gray-400">—</span>
  }
  return <span className="inline-block px-2 py-1 text-xs font-semibold text-red-700 bg-red-100 rounded">CRITICAL</span>
}

export default function DoctorLabResultsPage() {
  const qc = useQueryClient()
  const [selectedVisitId, setSelectedVisitId] = useState<string | null>(null)
  const [dateRange, setDateRange] = useState<{ from?: string; to?: string }>({})

  // The Lab API applies doctor, tenant, and facility scope before returning
  // verified orders. Fetch Visit display metadata only for those authorized IDs.
  const worklist = useWorklist(['verified-lab-result-orders'],
    paging => labService.listOrders({ status: 'verified', ...paging }), { staleTime: 5 * 60 * 1000 })
  const { items: verifiedOrders, isLoading: encountersLoading, isError: encountersError } = worklist

  const verifiedVisitIds = [...new Set(verifiedOrders.map(order => order.visit_id))]
  const { data: encounters = [] } = useQuery({
    queryKey: ['lab-result-encounters', verifiedVisitIds],
    queryFn: async (): Promise<ResultEncounter[]> => {
      const visits = await Promise.all(verifiedVisitIds.map(visitService.get))
      return visits.map(visit => ({
        visit,
        latestVerifiedAt: verifiedOrders
          .filter(order => order.visit_id === visit.id)
          .map(order => order.result?.verified_at)
          .filter((value): value is string => Boolean(value))
          .sort((left, right) => new Date(right).getTime() - new Date(left).getTime())[0],
      })).sort((left, right) =>
        new Date(right.latestVerifiedAt ?? right.visit.created_at).getTime()
        - new Date(left.latestVerifiedAt ?? left.visit.created_at).getTime(),
      )
    },
    enabled: verifiedVisitIds.length > 0,
    staleTime: 5 * 60 * 1000,
  })

  const { data: labOrders = [], isLoading, isError } = useQuery({
    queryKey: ['lab-results', selectedVisitId],
    queryFn: () => labService.listOrders({ visit_id: selectedVisitId!, status: 'verified' }),
    enabled: !!selectedVisitId,
    staleTime: 3 * 60 * 1000,
  })

  // WebSocket: real-time result updates
  useWebSocket('lab:update', useCallback(() => {
    qc.invalidateQueries({ queryKey: ['verified-lab-result-orders'] })
    qc.invalidateQueries({ queryKey: ['lab-result-encounters'] })
    if (selectedVisitId) {
      qc.invalidateQueries({ queryKey: ['lab-results', selectedVisitId] })
    }
  }, [selectedVisitId, qc]))

  // Transform lab orders + results into display table
  const tableRows: LabResultDisplay[] = labOrders.flatMap((order: LabOrder) => {
    const results = order.result?.results || {}
    const criticalFlags = order.result?.critical_flags || {}
    const testsArray = order.tests || []

    return testsArray.map((test: LabTestDisplay, idx: number) => {
      const resultKey = test.test_code || test.test
      return {
        testCode: resultKey || `Test ${idx + 1}`,
        testName: test.test_name || test.test || 'Unknown Test',
        resultValue: resultKey ? results[resultKey] || null : null,
        unit: test.unit || '—',
        referenceRange: test.reference_range || '—',
        criticalFlag: resultKey ? Boolean(criticalFlags[resultKey]) : false,
        flag: resultKey ? order.result?.flags?.[resultKey] : undefined,
        status: order.status,
        verifiedAt: order.result?.verified_at,
        verifiedBy: order.result?.verified_by_user_id,
      }
    })
  })

  // Apply date range filter if provided
  const filteredRows = dateRange.from || dateRange.to
    ? tableRows.filter(row => {
        if (!row.verifiedAt) return false
        const rowDate = localDay(new Date(row.verifiedAt))
        const fromMatch = !dateRange.from || rowDate >= dateRange.from
        const toMatch = !dateRange.to || rowDate <= dateRange.to
        return fromMatch && toMatch
      })
    : tableRows

  return (
    <div className="min-h-screen bg-gray-50 p-6">
      <div className="max-w-7xl mx-auto">
        {/* Header */}
        <div className="mb-6">
          <PageHeader title="Lab Results" />
          <p className="mt-2 text-sm text-gray-600">View verified lab test results for your patients</p>
        </div>

        {/* Filters */}
        <div className="bg-white rounded-lg shadow p-6 mb-6">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {/* Visit Filter */}
            <div>
              <label htmlFor="lab-visit" className="block text-sm font-medium text-gray-700 mb-2">Select Patient/Visit</label>
              <select
                id="lab-visit"
                value={selectedVisitId || ''}
                onChange={(e) => setSelectedVisitId(e.target.value || null)}
                className="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-indigo-500 focus:border-indigo-500"
              >
                <option value="">— Select a visit —</option>
                {encounters.map(({ visit, latestVerifiedAt }) => (
                  <option key={visit.id} value={visit.id}>
                    {visit.patient_name || visit.patient?.first_name || 'Unknown'} ({visit.patient?.uhid || 'Unknown'}) • {formatDate(visit.created_at)}{latestVerifiedAt ? ` • Verified ${formatDate(latestVerifiedAt)}` : ''}
                  </option>
                ))}
              </select>
            </div>

            {/* Date From */}
            <div>
              <label htmlFor="lab-date-from" className="block text-sm font-medium text-gray-700 mb-2">From Date</label>
              <input
                id="lab-date-from"
                type="date"
                value={dateRange.from || ''}
                onChange={(e) => setDateRange({ ...dateRange, from: e.target.value || undefined })}
                className="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-indigo-500 focus:border-indigo-500"
              />
            </div>

            {/* Date To */}
            <div>
              <label htmlFor="lab-date-to" className="block text-sm font-medium text-gray-700 mb-2">To Date</label>
              <input
                id="lab-date-to"
                type="date"
                value={dateRange.to || ''}
                onChange={(e) => setDateRange({ ...dateRange, to: e.target.value || undefined })}
                className="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-indigo-500 focus:border-indigo-500"
              />
            </div>
          </div>
        </div>

        {worklist.hasMore && <div className="mb-6"><LoadMore list={worklist} label="Load older results" /></div>}

        {/* Results Table */}
        {encountersLoading ? (
          <div className="bg-white rounded-lg shadow p-12 text-center" role="status">
            <p className="text-gray-500 text-base">Loading verified Lab results…</p>
          </div>
        ) : encountersError && encounters.length === 0 ? (
          <ListState list={worklist} isEmpty empty={null} />
        ) : encounters.length === 0 ? (
          <div className="bg-white rounded-lg shadow p-12 text-center">
            <p className="text-gray-500 text-base">No verified Lab results available</p>
          </div>
        ) : selectedVisitId ? (
          <div className="bg-white rounded-lg shadow overflow-hidden">
            {isLoading ? (
              <div className="text-center py-12" role="status">
                <p className="text-gray-500 text-sm">Loading lab results…</p>
              </div>
            ) : isError ? (
              <div className="text-center py-12" role="alert">
                <p className="text-red-600 text-sm">Could not load lab results. Please try again.</p>
              </div>
            ) : filteredRows.length > 0 ? (
              <>
              <ul className="space-y-1 border-b border-gray-200 px-6 py-3 text-sm text-gray-700">
                {labOrders.filter(order => Object.keys(order.result?.results ?? {}).length > 0).map(order => (
                  <li key={order.id} className="flex flex-wrap items-center gap-3">
                    <span>{`Ordered ${formatDate(order.ordered_at)}: ${order.tests.map(t => t.test_name || t.test).join(', ')}`}</span>
                    <LabReportButton orderId={order.id} own />
                    {order.corrections?.filter(c => c.verified_at).slice(-1).map(c => (
                      <span key={c.id} className="font-medium text-amber-800">Corrected on {formatDate(c.verified_at!)}: {c.reason}</span>
                    ))}
                  </li>
                ))}
              </ul>
              <ListTable className="w-full divide-y divide-gray-200">
                <thead className="bg-gray-50">
                  <tr>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Test Code</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Test Name</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Result</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Unit</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Reference Range</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Flag</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Status</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Verified</th>
                  </tr>
                </thead>
                <tbody className="bg-white divide-y divide-gray-200">
                  {filteredRows.map((row, idx) => (
                    <tr key={idx} className={row.criticalFlag ? 'bg-red-50' : ''}>
                      <td className="px-6 py-4 whitespace-nowrap text-sm font-mono text-gray-900">{row.testCode}</td>
                      <td className="px-6 py-4 text-sm text-gray-900">{row.testName}</td>
                      <td className={`px-6 py-4 whitespace-nowrap text-sm font-semibold ${row.criticalFlag ? 'text-red-700' : 'text-gray-900'}`}>
                        {row.resultValue || '—'}
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-600">{row.unit}</td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-600">{row.referenceRange}</td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm">
                        <CriticalBadge isCritical={row.criticalFlag} flag={row.flag} />
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm">
                        <StatusBadge kind="lab" status={row.status} />
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-600">{formatDate(row.verifiedAt)}</td>
                    </tr>
                  ))}
                </tbody>
              </ListTable>
              </>
            ) : (
              <div className="text-center py-12">
                <p className="text-gray-500 text-sm">No lab results found for this visit.</p>
              </div>
            )}
          </div>
        ) : (
          <div className="bg-white rounded-lg shadow p-12 text-center">
            <p className="text-gray-500 text-base">Select a patient/visit to view lab results</p>
          </div>
        )}
      </div>
    </div>
  )
}
