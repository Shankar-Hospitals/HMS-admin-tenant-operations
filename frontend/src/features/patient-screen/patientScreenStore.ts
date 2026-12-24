/** A-58: the doctor's side of the patient window: open it, and choose what it shows. */
import { create } from 'zustand'
import { useAuthStore } from '@/features/auth/authStore'
import {
  PATIENT_SCREEN_CHANNEL, PATIENT_SCREEN_PATH,
  type PatientInRoom, type PatientPrescriptionView, type ScreenBranding, type ScreenMessage, type ShownPicture, type Stroke,
} from './channel'

interface ScreenDetailed { availLeft: number; availTop: number; availWidth: number; availHeight: number }
interface ScreenDetails { screens: ScreenDetailed[]; currentScreen: ScreenDetailed }

/** Window Management API (Chrome and Edge, HTTPS only); absent elsewhere and from TypeScript's DOM types. */
type MultiScreenWindow = Window & {
  getScreenDetails?: () => Promise<ScreenDetails>
  screen: Screen & { isExtended?: boolean }
}

export const NOTICE = {
  blocked: 'The browser blocked the patient screen. Allow pop-ups for this site and try again.',
  oneDisplay: 'Only one display found. Press Windows + P and choose Extend. With Duplicate, the patient sees your screen.',
  manual: 'Drag the patient window to the second display once, then press Full screen on it.',
}

interface PatientScreenState {
  open: boolean
  /** Visit whose prescription is on the patient window. */
  showing: string | null
  /** Patient whose name and timer are on the patient window. */
  patient: PatientInRoom | null
  picture: ShownPicture | null
  strokes: Stroke[]
  notice: string | null
  /** Switched off on this computer: rooms without a second display. */
  roomOff: boolean
  openScreen: () => Promise<void>
  showPrescription: (view: PatientPrescriptionView) => void
  hidePrescription: () => void
  showPicture: (picture: ShownPicture) => void
  hidePicture: () => void
  draw: (strokes: Stroke[]) => void
  showPatient: (patient: PatientInRoom | null) => void
  setRoomOff: (off: boolean) => void
}

const ROOM_OFF_KEY = 'hms-patient-screen-off'
const channel = new BroadcastChannel(PATIENT_SCREEN_CHANNEL)
const send = (message: ScreenMessage) => channel.postMessage(message)

let branding: ScreenBranding = { hospitalName: null, logoUrl: null }
let prescription: PatientPrescriptionView | null = null
let patientWindow: Window | null = null

export const usePatientScreen = create<PatientScreenState>()((set) => ({
  open: false,
  showing: null,
  patient: null,
  picture: null,
  strokes: [],
  notice: null,
  roomOff: localStorage.getItem(ROOM_OFF_KEY) === 'true',

  openScreen: async () => {
    // Opened first: browsers only allow a pop-up directly inside the click.
    patientWindow = window.open(PATIENT_SCREEN_PATH, PATIENT_SCREEN_CHANNEL, 'popup,width=1200,height=800')
    if (!patientWindow) {
      set({ notice: NOTICE.blocked })
      return
    }
    const multi = window as MultiScreenWindow
    if (multi.screen.isExtended === false) {
      set({ notice: NOTICE.oneDisplay })
      return
    }
    try {
      const details = await multi.getScreenDetails!()
      const second = details.screens.find(s => s !== details.currentScreen)!
      patientWindow.moveTo(second.availLeft, second.availTop)
      patientWindow.resizeTo(second.availWidth, second.availHeight)
      set({ notice: null })
    } catch {
      // Not supported, not HTTPS, or the permission was refused.
      set({ notice: NOTICE.manual })
    }
  },

  showPrescription: (view) => {
    prescription = view
    set({ showing: view.visit_id, picture: null, strokes: [] })
    send({ type: 'prescription', prescription: view })
  },

  hidePrescription: () => {
    prescription = null
    set({ showing: null })
    send({ type: 'prescription', prescription: null })
  },

  showPicture: (picture) => {
    prescription = null
    set({ picture, strokes: [], showing: null })
    send({ type: 'picture', picture, strokes: [] })
  },

  hidePicture: () => {
    set({ picture: null, strokes: [] })
    send({ type: 'picture', picture: null, strokes: [] })
  },

  draw: (strokes) => {
    set({ strokes })
    send({ type: 'strokes', strokes })
  },

  showPatient: (patient) => {
    set({ patient })
    send({ type: 'patient', patient })
  },

  setRoomOff: (off) => {
    localStorage.setItem(ROOM_OFF_KEY, String(off))
    set({ roomOff: off })
    if (off) {
      clearScreen()
      patientWindow?.close()
    }
  },
}))

channel.onmessage = ({ data }: MessageEvent<ScreenMessage>) => {
  const { patient, picture, strokes } = usePatientScreen.getState()
  if (data.type === 'ready') {
    // A window that has just opened gets what this tab is showing.
    usePatientScreen.setState({
      open: true, showing: prescription?.visit_id ?? data.showing, patient: patient ?? data.patient,
    })
    send({ type: 'branding', branding })
    if (patient && !data.patient) send({ type: 'patient', patient })
    if (prescription && !data.showing) send({ type: 'prescription', prescription })
    if (picture) send({ type: 'picture', picture, strokes })
  } else if (data.type === 'closed') {
    prescription = null
    usePatientScreen.setState({ open: false, showing: null, picture: null, strokes: [], notice: null })
  } else if (data.type === 'prescription' || data.type === 'picture') {
    // Another HMS tab took over the patient window.
    prescription = null
    usePatientScreen.setState({
      showing: data.type === 'prescription' ? data.prescription?.visit_id ?? null : null, picture: null, strokes: [],
    })
  } else if (data.type === 'patient') {
    usePatientScreen.setState({ patient: data.patient })
  }
}
send({ type: 'ping' })

export function setScreenBranding(next: ScreenBranding) {
  branding = next
  send({ type: 'branding', branding })
}

/** Take this tab's prescription off the patient window; leaves another tab's alone. */
export function clearPrescription() {
  if (prescription) usePatientScreen.getState().hidePrescription()
}

export function clearPicture() {
  const { picture, hidePicture } = usePatientScreen.getState()
  if (picture) hidePicture()
}

/** Back to the hospital logo. */
export function clearScreen() {
  const { patient, showPatient } = usePatientScreen.getState()
  clearPrescription()
  clearPicture()
  if (patient) showPatient(null)
}

// Nothing about a patient stays on the window after the doctor signs out, is signed out, or closes the tab.
useAuthStore.subscribe(state => { if (!state.accessToken) clearScreen() })
window.addEventListener('pagehide', clearScreen)
