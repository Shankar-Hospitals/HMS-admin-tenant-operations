/** HMS-R047: turn online booking on, set its rules and copy the address for the website. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { copyText } from '@/lib/clipboard'
import { serverMessage } from '@/lib/serverMessage'
import { doctorService } from '@/services/clinicalService'
import { onlineBookingSettingsService, type BookingSettings } from '@/services/onlineBookingSettingsService'

const KEY = ['online-booking-settings']
const NUMBERS = [
  ['days_ahead', 'Days ahead that can be booked', 1, 90],
  ['min_notice_minutes', 'Minutes before the time when booking stops', 0, 2880],
  ['change_until_hours', 'Hours before the time when moving and cancelling stop', 0, 72],
] as const

function Form({ saved }: { saved: BookingSettings }) {
  const qc = useQueryClient()
  const [rules, setRules] = useState(saved)
  const [copied, setCopied] = useState(false)
  const { data: doctors } = useQuery({ queryKey: ['doctors'], queryFn: () => doctorService.list() })
  const save = useMutation({
    mutationFn: ({ enabled, days_ahead, min_notice_minutes, change_until_hours, hidden_doctor_ids, pay_online }: BookingSettings) =>
      onlineBookingSettingsService.save({ enabled, days_ahead, min_notice_minutes, change_until_hours, hidden_doctor_ids, pay_online }),
    onSuccess: next => { qc.setQueryData(KEY, next); setRules(next) },
  })
  const address = saved.page_path && window.location.origin + saved.page_path
  const change = (part: Partial<BookingSettings>) => { save.reset(); setRules(r => ({ ...r, ...part })) }
  return (
    <section aria-label="Online booking" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">Online booking</h2>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={rules.enabled} onChange={e => change({ enabled: e.target.checked })} />
        Patients may book, move and cancel appointments online
      </label>
      {(rules.enabled || saved.enabled) && !saved.sms_ready && <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-amber-900">No live SMS account is set up, so patients get no sign-in code and cannot book. Set it up on the Integrations page.</p>}
      {(rules.enabled || saved.enabled) && !saved.notice_ready && <p className="text-amber-900">No privacy notice is published, so patients are not asked for consent.</p>}
      <div className="grid gap-3 sm:grid-cols-3">
        {NUMBERS.map(([name, label, min, max]) => (
          <label key={name} className="flex flex-col justify-end text-gray-700">{label}
            <input type="number" min={min} max={max} value={rules[name]} onChange={e => change({ [name]: Number(e.target.value) })} className="mt-1 w-full rounded-md border px-3 py-2" />
          </label>
        ))}
      </div>
      <label className="block text-gray-700">Paying the consultation fee
        <select value={rules.pay_online} onChange={e => change({ pay_online: e.target.value as BookingSettings['pay_online'] })} className="mt-1 block w-full rounded-md border bg-white px-3 py-2 sm:w-auto">
          <option value="off">At the hospital only</option>
          <option value="optional">Online while booking, if the patient wants</option>
          <option value="required">Online while booking, always</option>
        </select>
      </label>
      {rules.pay_online !== 'off' && (saved.payments_ready
        ? <p className="text-gray-700">The payment goes on the bill at check-in. When an appointment is cancelled, the money is returned as set for online refunds on the Services and Prices page.</p>
        : <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-amber-900">No live Razorpay account of the hospital is set up, so patients book without paying. Set it up on the Integrations page.</p>)}
      {!!doctors?.length && (
        <fieldset>
          <legend className="mb-1 text-gray-700">Doctors patients can book (a doctor also needs a schedule):</legend>
          <div className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
            {doctors.map(d => (
              <label key={d.id} className="flex items-center gap-2">
                <input type="checkbox" checked={!rules.hidden_doctor_ids.includes(d.id)}
                  onChange={e => change({ hidden_doctor_ids: e.target.checked ? rules.hidden_doctor_ids.filter(id => id !== d.id) : [...rules.hidden_doctor_ids, d.id] })} />
                {d.full_name}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <button type="button" disabled={save.isPending} onClick={() => save.mutate(rules)} className="rounded-md bg-blue-600 px-4 py-2 font-medium text-white disabled:opacity-50">{save.isPending ? 'Saving…' : 'Save'}</button>
      {save.isSuccess && <span role="status" className="ml-3 text-green-700">Saved</span>}
      {save.isError && <p role="alert" className="text-red-700">{serverMessage(save.error, 'Not saved. Check the numbers.')}</p>}
      {saved.enabled && (address ? (
        <p className="flex flex-wrap items-center gap-2 border-t border-gray-200 pt-3 text-gray-700">
          Link for the website: <a className="break-all font-medium text-primary underline" href={address} target="_blank" rel="noreferrer">{address}</a>
          <button type="button" className="rounded-md border px-2.5 py-1 font-medium" onClick={() => { void copyText(address).then(setCopied) }}>{copied ? 'Copied' : 'Copy'}</button>
        </p>
      ) : <p role="alert" className="text-red-700">The hospital has no public address yet. Ask HMS support to set it.</p>)}
    </section>
  )
}

export default function OnlineBookingCard() {
  const { data } = useQuery({ queryKey: KEY, queryFn: onlineBookingSettingsService.get, retry: false })
  return data ? <Form saved={data} /> : null
}
