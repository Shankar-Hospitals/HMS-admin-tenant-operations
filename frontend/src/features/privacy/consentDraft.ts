import type { ConsentPurpose } from '@/services/consentService'

/** A-48: answers being collected for the privacy notice. ``shown`` confirms the notice was shown or read out. */
export interface ConsentDraft {
  shown: boolean
  purposes: Record<ConsentPurpose, boolean>
}

export const EMPTY_CONSENT: ConsentDraft = { shown: false, purposes: { treatment: false, messaging: false, research: false } }
