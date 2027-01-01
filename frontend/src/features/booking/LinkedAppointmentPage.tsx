/** HMS-R047 (A-24): opened from the link in a message. Shows that one appointment, to move or cancel it without signing in. */
import { useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import PageHeader from '@/components/shared/PageHeader'
import { statusOf, type BookingApi, type BookingInfo } from '@/services/bookingService'
import AppointmentCard from './AppointmentCard'
import BookingShell, { CallHospital, Problem } from './BookingShell'

function Linked({ api, info, token }: { api: BookingApi; info: BookingInfo; token: string }) {
  const qc = useQueryClient()
  const key = ['booking-linked', token]
  const { data, error, refetch } = useQuery({ queryKey: key, queryFn: () => api.linked(token), retry: 1 })
  if (data) {
    return (
      <AppointmentCard api={api} info={info} appointment={data} move={slot => api.moveLinked(token, slot)} cancel={() => api.cancelLinked(token)}
        onChanged={next => { qc.setQueryData(key, next); void qc.invalidateQueries({ queryKey: ['booking-slots'] }) }} />
    )
  }
  if (!error) return <p role="status" className="text-sm text-gray-600">Loading…</p>
  return statusOf(error) === 404 ? <Problem>This link is not valid any more. <CallHospital info={info} /></Problem>
    : <Problem>The appointment could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void refetch() }}>Try again</button></Problem>
}

export default function LinkedAppointmentPage() {
  const { token = '' } = useParams()
  return <BookingShell>{(api, info) => <><PageHeader title="Your appointment" /><Linked api={api} info={info} token={token} /></>}</BookingShell>
}
