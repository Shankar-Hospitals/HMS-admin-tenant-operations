/** A-59: the library of pictures for the patient screen: upload, approve (doctors) and retire. */
import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuthStore } from '@/features/auth/authStore'
import { patientPictureService, type PatientPicture, type PictureUpload } from '@/services/patientPictureService'

const STATUS_LABEL = { PENDING: 'Waiting for a doctor', APPROVED: 'Approved', RETIRED: 'Retired' }
const FIELDS: { name: Exclude<keyof PictureUpload, 'file'>; label: string; hint: string; required: boolean }[] = [
  { name: 'title', label: 'Title', hint: 'Knee arthritis', required: true },
  { name: 'icd10_codes', label: 'ICD-10 codes', hint: 'M17, M25.5 (M17 also covers M17.1)', required: true },
  { name: 'source', label: 'Where the picture came from', hint: 'Servier Medical Art, or drawn by the hospital', required: true },
  { name: 'licence', label: 'Permission to use it', hint: 'CC BY 4.0, purchased, or own work', required: true },
  { name: 'credit', label: 'Credit line shown under the picture', hint: 'Only if the licence asks for one', required: false },
]

function errorText(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : 'Something went wrong. Try again.'
}

export default function PatientPicturesPage() {
  const isDoctor = useAuthStore(s => s.user?.role === 'doctor')
  const qc = useQueryClient()
  const refresh = () => qc.invalidateQueries({ queryKey: ['patient-pictures'] })
  const { data: pictures = [] } = useQuery({
    queryKey: ['patient-pictures', 'all'], queryFn: () => patientPictureService.list({}),
  })
  const upload = useMutation({ mutationFn: patientPictureService.upload, onSuccess: refresh })
  const approve = useMutation({ mutationFn: patientPictureService.approve, onSuccess: refresh })
  const retire = useMutation({ mutationFn: patientPictureService.retire, onSuccess: refresh })
  const error = upload.error ?? approve.error ?? retire.error

  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget
    upload.mutate(Object.fromEntries(new FormData(form)) as unknown as PictureUpload, { onSuccess: () => form.reset() })
  }

  return (
    <div className="p-6 max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-gray-900">Patient pictures</h1>
        <p className="text-sm text-gray-500">
          Doctors can show a picture to a patient only after a doctor has approved it and its diagnosis codes.
        </p>
      </div>
      {error && <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{errorText(error)}</p>}
      <form onSubmit={submit} className="bg-white rounded-xl border border-gray-200 p-5 grid gap-4 sm:grid-cols-2">
        {FIELDS.map(f => (
          <label key={f.name} className="text-sm text-gray-700 space-y-1">
            <span className="font-medium">{f.label}{f.required ? ' *' : ''}</span>
            <input name={f.name} required={f.required} placeholder={f.hint}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm" />
          </label>
        ))}
        <label className="text-sm text-gray-700 space-y-1">
          <span className="font-medium">Picture (PNG, JPEG or WEBP, up to 8 MB) *</span>
          <input name="file" type="file" required accept="image/png,image/jpeg,image/webp" className="block w-full text-sm" />
        </label>
        <p className="sm:col-span-2 text-xs text-gray-500">Do not upload photos or scans that identify a patient.</p>
        <button type="submit" disabled={upload.isPending}
          className="justify-self-start bg-primary text-white px-5 py-2 rounded-lg text-sm font-medium disabled:opacity-60">
          {upload.isPending ? 'Uploading…' : 'Upload picture'}
        </button>
      </form>
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {pictures.filter(p => p.status !== 'RETIRED').map(p => (
          <li key={p.id} className="bg-white rounded-xl border border-gray-200 p-4 space-y-2 text-sm">
            <Preview picture={p} />
            <p className="font-semibold text-gray-900">{p.title}</p>
            <p className="text-gray-600">{p.icd10_codes.join(', ')}</p>
            <p className="text-xs text-gray-500">{p.source}, {p.licence}</p>
            <p className={p.status === 'APPROVED' ? 'text-emerald-700' : 'text-amber-700'}>{STATUS_LABEL[p.status]}</p>
            <div className="flex gap-3">
              {isDoctor && p.status === 'PENDING' && (
                <button type="button" onClick={() => approve.mutate(p.id)} disabled={approve.isPending}
                  className="bg-emerald-700 text-white px-3 py-1 rounded-lg text-xs font-medium disabled:opacity-60">Approve</button>
              )}
              <button type="button" onClick={() => retire.mutate(p.id)} disabled={retire.isPending}
                className="border border-gray-300 text-gray-700 px-3 py-1 rounded-lg text-xs font-medium disabled:opacity-60">Retire</button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Preview({ picture }: { picture: PatientPicture }) {
  const [large, setLarge] = useState(false)
  const { data } = useQuery({
    queryKey: ['patient-picture-image', picture.id], queryFn: () => patientPictureService.image(picture.id), staleTime: Infinity,
  })
  if (!data) return <div className="h-40 bg-gray-100 rounded-lg" />
  return (
    <>
      <button type="button" onClick={() => setLarge(true)} aria-label={`View ${picture.title} larger`} className="block w-full">
        <img src={data} alt={picture.title} className="h-40 w-full object-contain" />
      </button>
      {large && (
        <div role="dialog" aria-label={picture.title} onClick={() => setLarge(false)}
          className="fixed inset-0 z-50 bg-black/70 flex flex-col items-center justify-center gap-4 p-6">
          <img src={data} alt={picture.title} className="max-h-[85vh] max-w-full bg-white" />
          <button type="button" className="bg-white px-4 py-2 rounded-lg text-sm">Close</button>
        </div>
      )}
    </>
  )
}
