import type { DeliveryStatus } from '@/lib/signInMessage'
import { CopyButton } from './CopyButton'

const NOT_SENT: Record<Exclude<DeliveryStatus, 'sent'>, string> = {
  failed: 'The message could not be sent.',
  not_configured: 'No message was sent, because no SMS or WhatsApp service is set up for staff messages.',
  no_phone: 'No message was sent, because this person has no phone number in HMS.',
  not_requested: 'No message was sent, as you chose.',
}

/** HMS-R023: the username and one-time password, for an admin to hand over. They are never shown again. */
export default function SignInDetails({ name, username, password, phone, delivery }: {
  name: string
  username: string
  password: string
  phone?: string | null
  delivery: DeliveryStatus
}) {
  return (
    <div className="space-y-4">
      {delivery === 'sent' ? (
        <p role="status" className="rounded-lg border border-green-200 bg-green-50 px-3 py-2 text-sm text-green-900">
          The sign-in details were handed to the message service{phone ? <> for <strong>{phone}</strong></> : null}. If they do not arrive, give the details below in person.
        </p>
      ) : (
        <p role="alert" className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          <strong>{NOT_SENT[delivery]}</strong> Give the details below to {name} in person.
        </p>
      )}
      <dl className="divide-y divide-gray-200 rounded-lg border border-gray-200 bg-gray-50 text-sm">
        {([['Name', name], ['Username', username], ['Password', password]] as const).map(([label, value]) => (
          <div key={label} className="flex items-center gap-4 px-4 py-2.5">
            <dt className="w-24 flex-shrink-0 text-gray-500">{label}</dt>
            <dd className="flex-1 select-all break-all font-mono font-medium text-gray-900">{value}</dd>
            {label === 'Password' && <CopyButton text={value} ariaLabel="Copy password" className="rounded bg-gray-900 px-3 py-1 text-xs text-white" />}
          </div>
        ))}
      </dl>
      <p className="text-xs text-gray-600">This password is shown only now. It must be changed at the first sign-in.</p>
    </div>
  )
}
