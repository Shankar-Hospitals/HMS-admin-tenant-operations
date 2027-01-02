/**
 * HMS-R039: the one dictionary of status names. A screen shows a status with <StatusBadge kind="..." status={...} />
 * or statusText(kind, status), never the code itself. Codes are matched without regard to capitals.
 */
export type Tone = 'neutral' | 'waiting' | 'active' | 'done' | 'stopped'
type Entry = [label: string, tone: Tone]

/** The same word everywhere, unless the kind below says otherwise. */
const COMMON: Record<string, Entry> = {
  draft: ['Draft', 'neutral'],
  created: ['Not started', 'neutral'],
  pending: ['Pending', 'waiting'],
  requested: ['Requested', 'waiting'],
  submitted: ['Submitted', 'waiting'],
  assigned: ['Assigned', 'waiting'],
  open: ['Open', 'waiting'],
  in_progress: ['In progress', 'active'],
  active: ['Active', 'active'],
  approved: ['Approved', 'active'],
  sent: ['Sent', 'active'],
  dispatched: ['Dispatched', 'active'],
  completed: ['Completed', 'done'],
  closed: ['Closed', 'done'],
  received: ['Received', 'done'],
  resolved: ['Resolved', 'done'],
  reconciled: ['Reconciled', 'done'],
  rejected: ['Rejected', 'stopped'],
  cancelled: ['Cancelled', 'stopped'],
  expired: ['Expired', 'stopped'],
  failed: ['Failed', 'stopped'],
}

const KINDS = {
  visit: {
    registered: ['Registered', 'neutral'],
    waiting_for_nurse: ['Waiting for nurse', 'neutral'],
    in_pre_vital: ['With nurse', 'neutral'],
    waiting_for_doctor: ['Waiting for doctor', 'active'],
    in_consultation: ['With doctor', 'active'],
    consultation_completed: ['Completed', 'done'],
    closed: ['Completed', 'done'],
  },
  token: { checked_in: ['In queue', 'active'] },
  appointment: {
    held: ['Held for payment', 'waiting'],
    scheduled: ['Booked', 'active'],
    confirmed: ['Confirmed', 'active'],
    checked_in: ['Arrived', 'waiting'],
    no_show: ['Did not come', 'neutral'],
  },
  lab: {
    ordered: ['Ordered', 'neutral'],
    pending: ['Ordered', 'neutral'],
    sample_pending: ['Sample to collect', 'waiting'],
    sample_collected: ['Sample collected', 'active'],
    processing: ['Being tested', 'active'],
    result_ready: ['Result to verify', 'waiting'],
    verified: ['Verified', 'done'],
    cancelled: ['Declined', 'neutral'],
  },
  bill: {
    no_bill: ['No bill yet', 'neutral'],
    draft: ['Unpaid', 'waiting'],
    pending: ['Unpaid', 'waiting'],
    partially_paid: ['Part-paid', 'active'],
    paid: ['Paid', 'done'],
    refunded: ['Refunded', 'neutral'],
    partially_refunded: ['Part-refunded', 'neutral'],
  },
  package: { unpaid: ['Not paid', 'waiting'], paid: ['Paid', 'done'], ended: ['Cancelled or refunded', 'neutral'] },
  card: { unpaid: ['Not paid', 'waiting'], later: ['Starts later', 'neutral'], active: ['In use', 'done'] },
  packagePart: { open: ['To do', 'neutral'], started: ['Started', 'active'], done: ['Done', 'done'] },
  dispense: {
    draft: ['Not started', 'neutral'],
    validated: ['Checked', 'active'],
    reserved: ['Stock held', 'active'],
    ready_for_billing: ['Waiting for the bill', 'waiting'],
    billing_failed: ['Billing failed', 'stopped'],
    ready_to_confirm: ['Paid, ready to give', 'active'],
    confirmed: ['Given', 'done'],
    partially_fulfilled: ['Partly given', 'waiting'],
    outside_fulfilled: ['Bought outside', 'neutral'],
  },
  route: {
    awaiting_patient: ['On the way', 'waiting'],
    presented: ['Arrived', 'active'],
    presented_late: ['Arrived late', 'active'],
    in_service: ['Being served', 'active'],
    completed: ['Done', 'done'],
    not_presented: ['Not arrived', 'stopped'],
    declined: ['Declined', 'neutral'],
    external_purchase_confirmed: ['Bought outside', 'neutral'],
    external_lab_confirmed: ['Outside lab', 'neutral'],
  },
  referral: { referred: ['Referred', 'waiting'], booked: ['Booked', 'active'], seen: ['Seen', 'done'] },
  indent: { fulfilled: ['Fulfilled', 'done'] },
  certificate: { issued: ['Issued', 'done'], pending_signature: ['Awaiting signature', 'waiting'], signed: ['Signed', 'done'] },
  picture: { pending: ['Waiting for a doctor', 'waiting'], approved: ['Approved', 'done'], retired: ['Retired', 'neutral'] },
  integration: { live: ['Live', 'done'], test: ['Test', 'waiting'], disabled: ['Turned off', 'neutral'] },
  purchase: {
    submitted: ['Waiting for approval', 'waiting'],
    pending_approval: ['Waiting for approval', 'waiting'],
    sent: ['Sent to supplier', 'active'],
    partially_received: ['Partly received', 'active'],
    posted: ['Added to stock', 'done'],
  },
  return: {
    validated: ['Checked', 'active'],
    accepted: ['Accepted', 'active'],
    pending_validation: ['To be checked', 'waiting'],
    refund_pending: ['Refund pending', 'waiting'],
    refunded: ['Refunded', 'done'],
    restocked: ['Back in stock', 'done'],
    non_restockable: ['Not reusable', 'neutral'],
  },
  stock: {
    quarantined: ['Quarantined', 'waiting'],
    released: ['Released', 'done'],
    disposed: ['Disposed', 'neutral'],
    returned_to_supplier: ['Returned to supplier', 'neutral'],
    in_transit: ['In transit', 'active'],
    not_started: ['Not started', 'neutral'],
    acknowledged: ['Acknowledged', 'active'],
  },
  adjustment: { pending: ['Waiting for approval', 'waiting'], approved: ['Approved', 'done'], rejected: ['Refused', 'stopped'], withdrawn: ['Withdrawn', 'neutral'] },
  count: {
    submitted: ['Waiting for review', 'waiting'],
    recount_required: ['Recount needed', 'waiting'],
    recount_in_progress: ['Recounting', 'active'],
    resubmitted: ['Recount to review', 'waiting'],
    applied: ['Applied to stock', 'done'],
  },
} satisfies Record<string, Record<string, Entry>>

export type StatusKind = keyof typeof KINDS

function entry(kind: StatusKind, status: string): Entry {
  const code = status.trim().toLowerCase()
  const own: Record<string, Entry> = KINDS[kind]
  // A code that nobody has named yet is still shown as words.
  return own[code] ?? COMMON[code] ?? [(code.charAt(0).toUpperCase() + code.slice(1)).replace(/_/g, ' '), 'neutral']
}

export const statusText = (kind: StatusKind, status: string) => entry(kind, status)[0]
export const statusTone = (kind: StatusKind, status: string) => entry(kind, status)[1]

export const TONE_CLASS: Record<Tone, string> = {
  neutral: 'bg-gray-100 text-gray-700',
  waiting: 'bg-amber-50 text-amber-800',
  active: 'bg-blue-50 text-blue-800',
  done: 'bg-green-50 text-green-800',
  stopped: 'bg-red-50 text-red-800',
}
