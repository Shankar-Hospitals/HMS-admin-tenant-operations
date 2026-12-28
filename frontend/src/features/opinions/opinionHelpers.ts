/** A-64: wording and helpers shared by the opinion views. */
import { useQueryClient } from '@tanstack/react-query'
import type { OpinionItem } from '@/services/opinionService'

export const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'

export function errorText(err: unknown, fallback: string) {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : fallback
}

export function useRefreshOpinions() {
  const qc = useQueryClient()
  return () => qc.invalidateQueries({ queryKey: ['opinions'] })
}

export function statusText(o: OpinionItem) {
  switch (o.status) {
    case 'REQUESTED': return o.to_doctor_id ? 'Waiting for the opinion' : 'Waiting for a doctor to take it'
    case 'SEE_PATIENT':
      if (o.called_in_at) return 'Patient is with the specialist'
      return o.token_no ? `Wants to see the patient, token ${o.token_no}` : 'Wants to see the patient: send them to reception'
    case 'ANSWERED': return o.read_at ? 'Opinion received' : 'New opinion'
    case 'DECLINED': return 'Declined'
    case 'CANCELLED': return 'Cancelled'
  }
}

export function askedName(o: Pick<OpinionItem, 'to_doctor_name' | 'to_department_name'>) {
  return o.to_doctor_name ? `Dr. ${o.to_doctor_name}${o.to_department_name ? ` (${o.to_department_name})` : ''}` : o.to_department_name ?? ''
}
