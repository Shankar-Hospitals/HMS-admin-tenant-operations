import { fromProxy } from '@/lib/connectionStore'
import { serverMessage } from '@/lib/serverMessage'

/** Who may return money and cancel bills (BD-07: the billing role, never the desk). The server decides; this only shows. */
export const REFUND_ROLES = ['billing_officer', 'hospital_admin']

/** HMS-R044: a visit can have a bill per department. */
export const billName = (source?: string | null) =>
  source?.startsWith('pharmacy') ? 'Pharmacy bill' : source === 'lab' || source === 'visit_lab' ? 'Lab bill' : 'Hospital bill'

export const ACCOUNT_LABELS: Record<string, string> = { hospital: 'Hospital', pharmacy: 'Pharmacy', lab: 'Lab' }

export const rupees = (value: string | number) => Number(value).toLocaleString('en-IN', { style: 'currency', currency: 'INR' })

/** Sums are made in paise, so that 0.1 + 0.2 is 0.3. */
export const paise = (value: string | number | null | undefined) => Math.round(Number(value ?? 0) * 100)

export const METHOD_LABELS: Record<string, string> = { cash: 'Cash', upi: 'UPI', card: 'Card', razorpay: 'Online (Razorpay)', insurance: 'Insurance' }
export const methodLabel = (method?: string | null) => (method ? METHOD_LABELS[method.toLowerCase()] ?? method.replace(/_/g, ' ') : 'Not recorded')

/** The request may have been carried out although no answer came back. */
export function noAnswer(error: unknown): boolean {
  const { response } = (error ?? {}) as { response?: { status: number; data?: unknown } }
  return !response || fromProxy(response)
}

export const refusal = (error: unknown, fallback: string) =>
  noAnswer(error) ? 'HMS did not answer, so this may or may not be saved. Close this window and check the bill.' : serverMessage(error, fallback)
