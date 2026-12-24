import { useQuery } from '@tanstack/react-query'
import { patientClinicalService } from '@/services/patientClinicalService'
import { usePatientScreen } from './patientScreenStore'

/** A-58: the patient screen is used when the hospital turned it on and this room's computer did not turn it off. */
export function usePatientScreenSetting() {
  const { data } = useQuery({
    queryKey: ['patient-screen-setting'], queryFn: patientClinicalService.getPatientScreen, staleTime: 5 * 60_000,
  })
  const roomOff = usePatientScreen(s => s.roomOff)
  const hospitalOn = data?.enabled ?? false
  return { hospitalOn, active: hospitalOn && !roomOff, suggestFromNotes: data?.suggest_from_notes ?? false }
}
