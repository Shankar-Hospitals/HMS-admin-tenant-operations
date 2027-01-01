/** HMS-R049: opened from the link in a message after a visit. One question, answered once, without signing in. */
import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import PageHeader from '@/components/shared/PageHeader'
import { RATINGS } from '@/lib/ratings'
import { statusOf, type BookingApi, type BookingInfo } from '@/services/bookingService'
import BookingShell, { CallHospital, Problem } from './BookingShell'
import { BUTTON, CARD, FIELD } from './look'
import { dayName } from './when'

function Question({ api, info, token }: { api: BookingApi; info: BookingInfo; token: string }) {
  const [rating, setRating] = useState<number | null>(null)
  const [comments, setComments] = useState('')
  const { data, error, refetch } = useQuery({ queryKey: ['visit-feedback', token], queryFn: () => api.feedback(token), retry: 1, refetchOnWindowFocus: false })
  const give = useMutation({ mutationFn: () => api.giveFeedback(token, { rating: rating!, comments: comments.trim() || undefined }) })
  const answered = data?.answered || give.isSuccess || statusOf(give.error) === 409
  if (error) {
    return statusOf(error) === 404 ? <Problem>This link is not valid any more.</Problem>
      : <Problem>The page could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void refetch() }}>Try again</button></Problem>
  }
  if (!data) return <p role="status" className="text-sm text-gray-600">Loading…</p>
  if (answered) {
    return (
      <div role="status" className={`${CARD} text-gray-900`}>
        <p className="font-semibold">Thank you. Your answer reached the hospital.</p>
        {rating !== null && rating <= 2 && <p className="text-sm">We are sorry that it was not better. If you need help now: <CallHospital info={info} /></p>}
      </div>
    )
  }
  return (
    <form className={CARD} onSubmit={e => { e.preventDefault(); give.mutate() }}>
      <p className="text-sm text-gray-700">Your visit on {dayName(data.day)}{data.doctor_name && ` with ${data.doctor_name}`}</p>
      <fieldset>
        <legend className="mb-2 font-semibold text-gray-900">How was it?</legend>
        <div className="grid gap-2 sm:grid-cols-5">
          {RATINGS.map(({ value, label }) => (
            <label key={value} className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-sm ${rating === value ? 'border-primary bg-blue-50 font-medium text-gray-900' : 'border-gray-300 text-gray-800'}`}>
              <input type="radio" name="rating" value={value} checked={rating === value} onChange={() => setRating(value)} /> {label}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="block text-sm font-medium text-gray-700">Anything you want to tell us? (optional)
        <textarea rows={4} maxLength={1000} value={comments} onChange={e => setComments(e.target.value)} className={`mt-1 font-normal ${FIELD}`} />
      </label>
      <p className="text-sm text-gray-600">The hospital's management reads this. It is not for urgent questions. <CallHospital info={info} /></p>
      {give.isError && <Problem>Your answer was not sent. Please try again.</Problem>}
      <button type="submit" className={BUTTON} disabled={rating === null || give.isPending}>{give.isPending ? 'Sending…' : 'Send'}</button>
    </form>
  )
}

export default function VisitFeedbackPage() {
  const { token = '' } = useParams()
  return <BookingShell>{(api, info) => <><PageHeader title="Your visit" /><Question api={api} info={info} token={token} /></>}</BookingShell>
}
