/**
 * A-59: on the consultation page, suggests approved pictures for the diagnosis; the doctor picks, shows and draws.
 * A-60: when no picture matches a diagnosis code, the doctor can ask the local model for one that fits the notes.
 */
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { patientPictureService, type PatientPicture } from '@/services/patientPictureService'
import PictureBoard from './PictureBoard'
import { usePatientScreen } from './patientScreenStore'
import { usePatientScreenSetting } from './usePatientScreenSetting'

interface Props {
  codes: string[]
  /** The notes as they are in the form now, for the local model. */
  getNotes: () => string
}

const POLL_MS = 1500
const GIVE_UP_MS = 90_000

export default function PicturePanel(props: Props) {
  const { active, suggestFromNotes } = usePatientScreenSetting()
  return active ? <Panel {...props} suggestFromNotes={suggestFromNotes} /> : null
}

function Panel({ codes, getNotes, suggestFromNotes }: Props & { suggestFromNotes: boolean }) {
  const { open, picture, strokes, openScreen, showPicture, hidePicture, draw } = usePatientScreen()
  const [search, setSearch] = useState('')
  const [failed, setFailed] = useState(false)
  const [noNotes, setNoNotes] = useState(false)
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
  const left = useRef(false)
  useEffect(() => {
    left.current = false
    return () => { left.current = true }
  }, [])
  const fromNotes = useMutation({
    mutationFn: async () => {
      let answer = await patientPictureService.suggest(getNotes())
      const giveUp = Date.now() + GIVE_UP_MS
      while (answer.status === 'pending' && !left.current && Date.now() < giveUp) {
        await new Promise(resolve => setTimeout(resolve, POLL_MS))
        answer = await patientPictureService.suggestion(answer.id)
      }
      if (answer.status !== 'done') throw new Error('no suggestion')
      return answer.pictures
    },
  })
  const askNotes = () => {
    setNoNotes(!getNotes())
    if (getNotes()) fromNotes.mutate()
  }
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
      {found.length > 0 ? <Choices pictures={found.slice(0, 8)} onShow={show} /> : (
        <p className="text-xs text-gray-500">
          {words ? 'No approved picture has this name.'
            : codes.length ? 'No approved picture for this diagnosis.'
              : 'Add an ICD-10 diagnosis to see matching pictures, or search by name.'}
        </p>
      )}
      {suggestFromNotes && !words && suggested.length === 0 && (
        <div className="space-y-2">
          <button type="button" onClick={askNotes} disabled={fromNotes.isPending}
            className="border border-gray-300 text-gray-700 px-3 py-1 rounded-lg text-xs font-medium disabled:opacity-60">
            {fromNotes.isPending ? 'Reading the notes…' : 'Suggest from the notes'}
          </button>
          {noNotes && <p role="alert" className="text-xs text-red-700">Write some notes first.</p>}
          {fromNotes.isError && (
            <p role="alert" className="text-xs text-red-700">No suggestion this time. Try again, or search by name.</p>
          )}
          {fromNotes.isSuccess && (fromNotes.data.length > 0 ? (
            <>
              <p className="text-xs text-gray-600">Suggested by a computer from the notes. Check that the picture fits before you show it.</p>
              <Choices pictures={fromNotes.data} onShow={show} />
            </>
          ) : <p className="text-xs text-gray-500">No approved picture fits the notes. You can search by name.</p>)}
        </div>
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

function Choices({ pictures, onShow }: { pictures: PatientPicture[]; onShow: (p: PatientPicture) => Promise<void> }) {
  return (
    <ul className="flex flex-wrap gap-2">
      {pictures.map(p => (
        <li key={p.id}>
          <button type="button" onClick={() => void onShow(p)}
            className="border border-primary text-primary px-3 py-1 rounded-lg text-xs font-medium hover:bg-primary/5">
            Show {p.title}
          </button>
        </li>
      ))}
    </ul>
  )
}
