import type { CriticalValue, LabResultFlag } from '@/types/common'

/** "Haemoglobin 3.1 g/dL, below 7" */
export function criticalText(v: CriticalValue): string {
  const value = [v.test_name, v.value, v.unit].filter(Boolean).join(' ')
  if (!v.direction) return `${value}, marked critical by the lab`
  return `${value}, ${v.direction === 'low' ? 'below' : 'above'} ${v.limit}`
}

/** Short label of a result's flag; null for a normal result. */
export function flagLabel(flag: LabResultFlag | undefined): string | null {
  if (!flag) return null
  if (flag.level === 'unchecked') return 'Not checked'
  const side = flag.direction === 'low' ? ' low' : flag.direction === 'high' ? ' high' : ''
  return flag.level === 'critical' ? `Critical${side}` : side === ' low' ? 'Low' : 'High'
}
