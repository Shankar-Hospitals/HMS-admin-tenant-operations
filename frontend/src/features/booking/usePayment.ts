/**
 * HMS-R047: paying the fee in Razorpay's window. What the window says is not believed: HMS asks Razorpay, and the time is
 * booked only when the money is there.
 */
import { useEffect, useRef, useState } from 'react'
import { loadRazorpayScript } from '@/lib/razorpay'
import { serverMessage } from '@/lib/serverMessage'
import type { BookingApi, BookingInfo, PaymentOrder } from '@/services/bookingService'

const ASKS = 8, EVERY_MS = 2500
const UNSURE = 'We do not know yet whether your payment arrived. Do not pay again: look under My appointments in a few minutes. If it came too late, it is returned to you.'

export function usePayment(api: BookingApi, info: BookingInfo, onStarted: (order: PaymentOrder) => void, onBooked: () => void) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const here = useRef(true)
  useEffect(() => { here.current = true; return () => { here.current = false } }, [])

  const stop = (text = '') => { if (here.current) { setBusy(false); setMessage(text) } }
  /** Asks until the money is there; once when the patient closed the window, because a UPI payment may still have gone through. */
  const settle = async (id: string, asks: number, otherwise: string) => {
    for (let n = 0; n < asks && here.current; n++) {
      if (n) await new Promise(next => setTimeout(next, EVERY_MS))
      try {
        const now = await api.checkPayment(id)
        if (now.paid_online && now.status !== 'held') { if (here.current) onBooked(); return }
      } catch { otherwise = UNSURE }
    }
    stop(otherwise)
  }

  const pay = async (id: string) => {
    setBusy(true); setMessage('')
    try {
      const [order, loaded] = await Promise.all([api.pay(id), loadRazorpayScript()])
      if (!here.current) return
      onStarted(order)
      if (!loaded) { stop('The payment window could not be opened. Please check your connection and try again.'); return }
      let paid = false
      const checkout = new window.Razorpay({
        key: order.key_id, order_id: order.order_id, amount: order.amount_paise, currency: order.currency,
        name: info.hospital_name, description: 'Consultation fee', redirect: false,
        handler: () => { paid = true; void settle(id, ASKS, UNSURE) },
        modal: { ondismiss: () => { if (!paid) void settle(id, 1, 'The fee was not paid, so the appointment is not booked yet.') } },
      }) as { open: () => void }
      checkout.open()
    } catch (error) {
      stop(serverMessage(error, 'The payment could not be started.'))
    }
  }
  return { pay, busy, message }
}
