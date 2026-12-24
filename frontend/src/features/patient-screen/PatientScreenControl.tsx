/** A-58: opens the patient window from the doctor's pages and says what the patient can see right now. */
import { useEffect } from 'react'
import { useTenantBranding } from '@/hooks/useTenantBranding'
import type { Visit } from '@/types/common'
import { setScreenBranding, usePatientScreen } from './patientScreenStore'
import { usePatientScreenSetting } from './usePatientScreenSetting'

export default function PatientScreenControl({ visit }: { visit?: Visit | null }) {
  const {
    open, showing, patient, picture, notice, openScreen, hidePrescription, showPatient, setRoomOff,
  } = usePatientScreen()
  const { hospitalOn, active } = usePatientScreenSetting()
  const { hospitalName, logoUrl } = useTenantBranding()
  useEffect(() => setScreenBranding({ hospitalName, logoUrl }), [hospitalName, logoUrl])

  if (!hospitalOn) return null
  const button = 'border border-gray-300 text-gray-700 px-3 py-1 rounded-lg text-xs font-medium hover:bg-gray-50'
  if (!active) {
    return (
      <section aria-label="Patient screen" className="flex items-center gap-3 text-sm text-gray-600">
        Patient screen: off on this computer
        <button type="button" onClick={() => setRoomOff(false)} className={button}>Turn on for this room</button>
      </section>
    )
  }
  const enteredAt = visit?.status?.toUpperCase() === 'IN_CONSULTATION' ? visit.consultation_started_at : null
  return (
    <section aria-label="Patient screen" className="space-y-1 text-sm text-gray-600">
      <div className="flex items-center gap-3 flex-wrap">
        <span>
          Patient screen: {!open ? 'closed'
            : showing ? <strong className="text-emerald-700">showing the prescription</strong>
              : picture ? <strong className="text-emerald-700">showing the picture “{picture.title}”</strong>
              : patient ? <>showing <strong>{patient.name}</strong> and the timer</>
                : 'showing the hospital logo'}
        </span>
        {!open && <button type="button" onClick={() => void openScreen()} className={button}>Open patient screen</button>}
        {open && showing && <button type="button" onClick={hidePrescription} className={button}>Hide prescription</button>}
        {open && !showing && !picture && patient && <button type="button" onClick={() => showPatient(null)} className={button}>Hide name</button>}
        {open && !showing && !picture && visit && enteredAt && patient?.visit_id !== visit.id && (
          <button type="button" className={button}
            onClick={() => showPatient({ visit_id: visit.id, name: visit.patient_name ?? '', entered_at: enteredAt })}>
            Show name and timer
          </button>
        )}
        <button type="button" onClick={() => setRoomOff(true)} className="text-xs text-gray-500 hover:underline">
          Turn off for this room
        </button>
      </div>
      {notice && <p role="status" className="text-xs text-amber-700">{notice}</p>}
    </section>
  )
}
