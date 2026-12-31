import { useQuery } from '@tanstack/react-query'
import { vitalsService } from '@/services/visitService'

/** HMS-R045: whether this person's screen offers to send a patient on without vitals. The server checks again. */
export function useMaySkipVitals() {
  const { data } = useQuery({ queryKey: ['vitals-skip-allowed'], queryFn: vitalsService.skipAllowed, retry: false, staleTime: 5 * 60_000 })
  return data === true
}
