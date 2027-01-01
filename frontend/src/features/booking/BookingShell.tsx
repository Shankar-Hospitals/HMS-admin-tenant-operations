/** HMS-R047: the frame of the public booking pages: the hospital's name, and whether online booking is open. */
import { useMemo, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { bookingApi, statusOf, type BookingApi, type BookingInfo } from '@/services/bookingService'

export const Problem = ({ children }: { children: ReactNode }) =>
  <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{children}</p>

export const CallHospital = ({ info }: { info: BookingInfo }) => info.contact_phone
  ? <>Please call the hospital: <a className="font-medium underline" href={`tel:${info.contact_phone}`}>{info.contact_phone}</a>.</>
  : <>Please call the hospital.</>

export default function BookingShell({ children }: { children: (api: BookingApi, info: BookingInfo) => ReactNode }) {
  const { slug = '' } = useParams()
  const api = useMemo(() => bookingApi(slug), [slug])
  const { data: info, error, refetch } = useQuery({ queryKey: ['booking', slug, 'info'], queryFn: api.info, retry: 1 })
  return (
    <div className="min-h-screen bg-gray-50">
      <header className="border-b border-gray-200 bg-white">
        <div className="mx-auto flex max-w-2xl items-center gap-3 px-4 py-3">
          {info?.logo_url && <img src={info.logo_url} alt="" className="h-10 w-10 rounded object-contain" />}
          <p className="text-lg font-semibold text-gray-900">{info?.hospital_name ?? 'Appointments'}</p>
        </div>
      </header>
      <main className="mx-auto max-w-2xl space-y-4 px-4 py-5">
        {info ? children(api, info) : !error ? <p role="status" className="text-sm text-gray-600">Loading…</p>
          : statusOf(error) === 404 ? <Problem>There is no booking page at this address.</Problem>
            : <Problem>The page could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void refetch() }}>Try again</button></Problem>}
      </main>
    </div>
  )
}
