/** A-59: on the consultation page, suggests approved pictures for the diagnosis; the doctor picks, shows and draws. */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { patientPictureService, type PatientPicture } from '@/services/patientPictureService'
import PictureBoard from './PictureBoard'
import { usePatientScreen } from './patientScreenStore'
import { usePatientScreenSetting } from './usePatientScreenSetting'

export default function PicturePanel({ codes }: { codes: string[] }) {
  const { active } = usePatientScreenSetting()
  return active ? <Panel codes={codes} /> : null
}

function Panel({ codes }: { codes: string[] }) {
  const { open, picture, strokes, openScreen, showPicture, hidePicture, draw } = usePatientScreen()
  const [search, setSearch] = useState('')
  const [failed, setFailed] = useState(false)
  const { data: approved = [] } = useQuery({
    queryKey: ['patient-pictures', 'APPROVED'],
    queryFn: () => patientPictureService.list({ status: 'APPROVED' }),
    staleTime: 60_000,
  })
  const { data: suggested = [] } = useQuery({
    queryKey: ['patient-pictures', 'codes', codes],
    queryFn: () => patientPictureService.list({ codes }),
    enabled: codes.length > 0,
    staleTime: 60_000,
  })
  const words = search.trim().toLowerCase()
  const found = words ? approved.filter(p => p.title.toLowerCase().includes(words)) : suggested

  const show = async (p: PatientPicture) => {
    setFailed(false)
    if (!open) void openScreen()
    try {
      showPicture({ title: p.title, credit: p.credit, image: await patientPictureService.image(p.id) })
    } catch {
      setFailed(true)
    }
  }

  return (
    <section aria-label="Pictures for the patient" className="bg-white rounded-xl border border-gray-200 p-4 space-y-3 text-sm">
      <div className="flex items-center gap-3">
        <h2 className="font-semibold text-gray-700">Pictures for the patient</h2>
        <input value={search} onChange={e => setSearch(e.target.value)} aria-label="Search pictures"
          placeholder="Search by name" className="ml-auto border border-gray-300 rounded-lg px-3 py-1 text-sm" />
      </div>
      {found.length > 0 ? (
        <ul className="flex flex-wrap gap-2">
          {found.slice(0, 8).map(p => (
            <li key={p.id}>
              <button type="button" onClick={() => void show(p)}
                className="border border-primary text-primary px-3 py-1 rounded-lg text-xs font-medium hover:bg-primary/5">
                Show {p.title}
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-gray-500">
          {words ? 'No approved picture has this name.'
            : codes.length ? 'No approved picture for this diagnosis.'
              : 'Add an ICD-10 diagnosis to see matching pictures, or search by name.'}
        </p>
      )}
      {failed && <p role="alert" className="text-xs text-red-700">The picture could not be shown. Try again.</p>}
      {picture && (
        <div className="space-y-2">
          <p className="text-xs text-gray-600">The patient sees this picture. Draw on it with the mouse or a pen.</p>
          <PictureBoard picture={picture} strokes={strokes} onDraw={draw} maxHeight="20rem" maxWidth="100%" />
          <div className="flex gap-3">
            <button type="button" onClick={() => draw([])} disabled={!strokes.length}
              className="border border-gray-300 text-gray-700 px-3 py-1 rounded-lg text-xs font-medium disabled:opacity-60">
              Clear drawing
            </button>
            <button type="button" onClick={hidePicture}
              className="border border-gray-300 text-gray-700 px-3 py-1 rounded-lg text-xs font-medium">
              Hide picture
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
