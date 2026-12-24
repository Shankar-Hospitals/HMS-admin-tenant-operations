/**
 * A-58: the patient window on the consulting room's second display.
 *
 * Shows the hospital logo, the patient the doctor called in with a running timer, or the prescription or picture
 * the doctor chose to display. It calls no API and stores nothing: everything arrives from the doctor's tab, so
 * closing or reloading it leaves no patient data behind.
 */
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import hospitalLogo from '../../../logo/hospital-logo-design-vector-medical-cross_53876-136743.avif'
import {
  PATIENT_SCREEN_CHANNEL,
  type PatientInRoom, type PatientMedicineView, type PatientPrescriptionView, type ScreenBranding, type ScreenMessage,
  type ShownPicture, type Stroke,
} from './channel'
import PictureBoard from './PictureBoard'

const FREQUENCY_WORDS: Record<string, string> = {
  OD: 'Once a day', BD: 'Twice a day', TID: 'Three times a day', QID: 'Four times a day', SOS: 'Only when needed',
  QHS: 'Every night at bedtime', Q4H: 'Every 4 hours', Q6H: 'Every 6 hours', Q8H: 'Every 8 hours',
}
const TIMES = ['Morning', 'Afternoon', 'Evening', 'Night']
const MAX_FONT = 26
const MIN_FONT = 13

/** "1-0-1-0" → the dose for each time of day; null for any other frequency. */
function dosesByTime(frequency?: string | null): string[] | null {
  const parts = frequency?.split('-').map(p => p.trim()) ?? []
  return parts.length === 4 && parts.every(p => /^[0-9½.]+$/.test(p)) ? parts : null
}

export default function PatientScreenPage() {
  const [branding, setBranding] = useState<ScreenBranding>({ hospitalName: null, logoUrl: null })
  const [prescription, setPrescription] = useState<PatientPrescriptionView | null>(null)
  const [patient, setPatient] = useState<PatientInRoom | null>(null)
  const [picture, setPicture] = useState<ShownPicture | null>(null)
  const [strokes, setStrokes] = useState<Stroke[]>([])
  const [fullscreen, setFullscreen] = useState(false)
  const onScreen = useRef<{ showing: string | null; patient: PatientInRoom | null }>({ showing: null, patient: null })

  useEffect(() => {
    document.title = 'Patient screen'
    const channel = new BroadcastChannel(PATIENT_SCREEN_CHANNEL)
    const send = (message: ScreenMessage) => channel.postMessage(message)
    channel.onmessage = ({ data }: MessageEvent<ScreenMessage>) => {
      if (data.type === 'ping') send({ type: 'ready', ...onScreen.current })
      if (data.type === 'branding') setBranding(data.branding)
      if (data.type === 'prescription') {
        onScreen.current.showing = data.prescription?.visit_id ?? null
        setPrescription(data.prescription)
        setPicture(null)
      }
      if (data.type === 'picture') {
        onScreen.current.showing = null
        setPrescription(null)
        setPicture(data.picture)
        setStrokes(data.strokes)
      }
      if (data.type === 'strokes') setStrokes(data.strokes)
      if (data.type === 'patient') {
        onScreen.current.patient = data.patient
        setPatient(data.patient)
      }
    }
    const onClose = () => send({ type: 'closed' })
    const onFullscreen = () => setFullscreen(!!document.fullscreenElement)
    window.addEventListener('pagehide', onClose)
    document.addEventListener('fullscreenchange', onFullscreen)
    send({ type: 'ready', showing: null, patient: null })
    return () => {
      window.removeEventListener('pagehide', onClose)
      document.removeEventListener('fullscreenchange', onFullscreen)
      channel.close()
    }
  }, [])

  const logo = <img src={branding.logoUrl || hospitalLogo} alt="" className="object-contain" />
  return (
    <div className="h-screen bg-white text-gray-900 overflow-hidden">
      {picture ? (
        <main className="h-full flex flex-col items-center justify-center gap-6 p-6">
          <h1 className="text-4xl font-semibold">{picture.title}</h1>
          <PictureBoard picture={picture} strokes={strokes} maxHeight="80vh" maxWidth="94vw" />
        </main>
      ) : prescription ? (
        <PrescriptionView prescription={prescription} branding={branding} logo={logo}
          timer={patient?.visit_id === prescription.visit_id ? <Timer since={patient.entered_at} /> : null} />
      ) : patient ? (
        <main className="h-full flex flex-col items-center justify-center gap-8 text-center [&>img]:h-28">
          {logo}
          <h1 className="text-7xl font-semibold">{patient.name}</h1>
          <p className="text-3xl text-gray-600">
            In the room since {new Date(patient.entered_at).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })}
          </p>
          <p className="text-8xl font-semibold text-primary"><Timer since={patient.entered_at} /></p>
        </main>
      ) : (
        <main className="h-full flex flex-col items-center justify-center gap-10 [&>img]:h-64">
          {logo}
          <h1 className="text-5xl font-semibold">{branding.hospitalName ?? 'Welcome'}</h1>
        </main>
      )}
      {!fullscreen && (
        <button type="button" onClick={() => void document.documentElement.requestFullscreen()}
          className="fixed bottom-3 right-3 bg-white border border-gray-300 text-gray-600 px-3 py-1.5 rounded-lg text-sm">
          Full screen
        </button>
      )}
    </div>
  )
}

/** Time since the patient was called in, as 7:05 or 1:07:05. */
function Timer({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  // This computer's clock can be slightly behind the server's.
  const seconds = Math.max(0, Math.floor((now - new Date(since).getTime()) / 1000))
  const two = (n: number) => String(n).padStart(2, '0')
  const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
  return <span role="timer" className="tabular-nums">{h ? `${h}:${two(m)}` : m}:{two(s)}</span>
}

function PrescriptionView({ prescription, branding, logo, timer }: {
  prescription: PatientPrescriptionView
  branding: ScreenBranding
  logo: React.ReactNode
  timer: React.ReactNode
}) {
  const page = useRef<HTMLElement>(null)

  // The patient cannot scroll this display, so shrink the text until everything fits.
  useLayoutEffect(() => {
    const fit = () => {
      const el = page.current!
      let size = MAX_FONT
      el.style.fontSize = `${size}px`
      while (el.scrollHeight > el.clientHeight && size > MIN_FONT) el.style.fontSize = `${--size}px`
    }
    fit()
    window.addEventListener('resize', fit)
    return () => window.removeEventListener('resize', fit)
  }, [prescription])

  const { medicines, lab_tests: labTests, instructions } = prescription
  return (
    <main ref={page} className="h-full overflow-y-auto p-[1.2em] flex flex-col gap-[0.9em]">
      <header className="flex items-center gap-[0.8em] [&>img]:h-[2.6em]">
        {logo}
        <div className="flex-1">
          <h1 className="text-[1.3em] font-semibold leading-tight">Prescription for {prescription.patient_name}</h1>
          <p className="text-[0.8em] text-gray-600">
            {[prescription.doctor_name, branding.hospitalName].filter(Boolean).join(', ')}
          </p>
        </div>
        {timer && <p className="text-[1.1em] text-gray-600">{timer}</p>}
      </header>
      <ol className={`grid gap-[0.7em] ${medicines.length > 3 ? 'grid-cols-2' : 'grid-cols-1'}`}>
        {medicines.map((m, i) => <Medicine key={i} number={i + 1} medicine={m} language={prescription.language} />)}
      </ol>
      {labTests.length > 0 && (
        <section>
          <h2 className="font-semibold">Tests to be done</h2>
          <ul className="list-disc pl-[1.2em]">
            {labTests.map(t => <li key={t.test_name}>{t.test_name}{t.notes ? ` (${t.notes})` : ''}</li>)}
          </ul>
        </section>
      )}
      {instructions && (
        <section>
          <h2 className="font-semibold">Instructions</h2>
          <p className="whitespace-pre-line">{instructions}</p>
        </section>
      )}
    </main>
  )
}

function Medicine({ number, medicine: m, language }: {
  number: number
  medicine: PatientMedicineView
  language?: string | null
}) {
  const doses = dosesByTime(m.frequency)
  const words = m.translation
  const translated = words && [words.medicine, words.frequency, words.timing, words.duration].filter(Boolean).join(', ')
  const timing = m.timing && m.timing !== 'N/A' ? m.timing : null
  const route = m.route && m.route !== 'oral' ? m.route : null
  return (
    <li className="border border-gray-300 rounded-xl p-[0.8em] space-y-[0.4em]">
      <p className="text-[1.2em] font-semibold leading-tight">
        {number}. {m.medicine}{m.strength && !m.medicine.includes(m.strength) ? ` ${m.strength}` : ''}
      </p>
      <p>{[m.dose, !doses && (FREQUENCY_WORDS[m.frequency ?? ''] ?? m.frequency), timing, route, m.duration && `for ${m.duration}`]
        .filter(Boolean).join(', ')}</p>
      {doses && (
        <dl className="grid grid-cols-4 gap-[0.4em] text-center">
          {TIMES.map((time, i) => {
            const taken = Number(doses[i].replace('½', '.5')) > 0
            return (
              <div key={time} className={`rounded-lg py-[0.3em] ${taken ? 'bg-primary text-primary-foreground' : 'bg-gray-100 text-gray-600'}`}>
                <dt className="text-[0.75em]">{time}</dt>
                <dd className="text-[1.2em] font-semibold leading-tight">{taken ? doses[i] : 'None'}</dd>
              </div>
            )
          })}
        </dl>
      )}
      {translated && <p lang={language ?? undefined}>{translated}</p>}
      {m.instructions && <p className="text-gray-700">{m.instructions}</p>}
    </li>
  )
}
