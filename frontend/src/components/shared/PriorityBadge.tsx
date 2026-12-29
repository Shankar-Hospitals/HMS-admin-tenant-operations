import type { QueuePriority } from '@/types/common'

/** HMS-R020: the same words and colours on the token desk, the nurse's list and the doctor's list. */
const BADGE: Record<QueuePriority, [label: string, style: string]> = {
  emergency: ['Emergency', 'bg-red-100 text-red-800 border-red-300'],
  urgent: ['Urgent', 'bg-orange-100 text-orange-800 border-orange-300'],
  pregnant: ['Pregnant', 'bg-pink-100 text-pink-800 border-pink-300'],
  disabled: ['Disabled', 'bg-indigo-100 text-indigo-800 border-indigo-300'],
  senior_citizen: ['Senior citizen', 'bg-yellow-100 text-yellow-800 border-yellow-300'],
  normal: ['Normal', 'bg-gray-100 text-gray-600 border-gray-200'],
}

/** `showNormal` is for tables with a priority column; elsewhere an ordinary patient has no badge. */
export default function PriorityBadge({ priority, showNormal = false }: { priority?: string; showNormal?: boolean }) {
  if (!priority || (priority === 'normal' && !showNormal)) return null
  const [label, style] = BADGE[priority as QueuePriority] ?? [priority.replace(/_/g, ' '), BADGE.normal[1]]
  return <span className={`whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-semibold ${style}`}>{label}</span>
}
