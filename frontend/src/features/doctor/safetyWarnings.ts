import type { SafetyWarning } from '@/services/clinicalService'

/** Item indexes that need a reason: each blocking warning is covered by a reason on its item (or on the
 *  other item of a pair inside this prescription). */
export function itemsNeedingReason(warnings: SafetyWarning[]): number[] {
  return [...new Set(warnings.filter(w => w.blocking).map(w => w.item_index))].sort((a, b) => a - b)
}

export function reasonsComplete(warnings: SafetyWarning[], reasons: Record<number, string>): boolean {
  const has = (i?: number) => i !== undefined && Boolean(reasons[i]?.trim())
  return warnings.filter(w => w.blocking).every(w => has(w.item_index) || has(w.other_index))
}
