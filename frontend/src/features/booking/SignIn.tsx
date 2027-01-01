/** HMS-R047: sign in with a code sent to the phone. */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import { serverMessage } from '@/lib/serverMessage'
import type { BookingApi } from '@/services/bookingService'
import { Problem } from './BookingShell'
import { BUTTON, CARD, FIELD } from './look'

export default function SignIn({ api, onDone }: { api: BookingApi; onDone: () => void }) {
  const [phone, setPhone] = useState('')
  const [code, setCode] = useState('')
  const send = useMutation({ mutationFn: (to: string) => api.sendCode(to), onSuccess: () => setCode('') })
  const verify = useMutation({ mutationFn: (sent: { challenge_id: string; code: string }) => api.verify(sent.challenge_id, sent.code), onSuccess: onDone })
  const sent = send.data
  return (
    <section aria-label="Your phone" className={CARD}>
      <h2 className="font-semibold text-gray-900">Your phone</h2>
      <form className="space-y-3" onSubmit={e => { e.preventDefault(); verify.reset(); send.mutate(phone) }}>
        <FormField label="Mobile number">
          <input type="tel" inputMode="numeric" autoComplete="tel-national" required maxLength={16} value={phone} className={FIELD}
            onChange={e => { setPhone(e.target.value); send.reset() }} placeholder="10 digits" />
        </FormField>
        {send.isError && <Problem>{serverMessage(send.error, 'The code could not be sent.')}</Problem>}
        <button type="submit" disabled={send.isPending || phone.replace(/\D/g, '').length < 10} className={sent ? 'text-sm font-medium text-primary underline disabled:opacity-50' : BUTTON}>
          {send.isPending ? 'Sending…' : sent ? 'Send a new code' : 'Send me a code'}
        </button>
      </form>
      {sent && (
        <form className="space-y-3 border-t border-gray-200 pt-3" onSubmit={e => { e.preventDefault(); verify.mutate({ challenge_id: sent.challenge_id, code: code.trim() }) }}>
          <p role="status" className="text-sm text-gray-700">If the number is right, an SMS with a code arrives within a minute. It works for {Math.round(sent.expires_in / 60)} minutes.</p>
          <FormField label="Code from the SMS">
            <input inputMode="numeric" autoComplete="one-time-code" autoFocus required maxLength={10} pattern="\d*" value={code} className={FIELD} onChange={e => setCode(e.target.value)} />
          </FormField>
          {verify.isError && <Problem>{serverMessage(verify.error, 'The code could not be checked.')}</Problem>}
          <button type="submit" disabled={verify.isPending || code.trim().length < 4} className={BUTTON}>{verify.isPending ? 'Checking…' : 'Continue'}</button>
        </form>
      )}
    </section>
  )
}
