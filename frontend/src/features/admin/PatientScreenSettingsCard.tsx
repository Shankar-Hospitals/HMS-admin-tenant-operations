import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { patientClinicalService } from '@/services/patientClinicalService'

/** A-58: turns the patient-facing second display on for this hospital's consulting rooms. */
export default function PatientScreenSettingsCard() {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['patient-screen-setting'], queryFn: patientClinicalService.getPatientScreen })
  const save = useMutation({
    mutationFn: (enabled: boolean) => patientClinicalService.putPatientScreen(enabled),
    onSuccess: (next) => qc.setQueryData(['patient-screen-setting'], next),
  })
  if (!data) return null
  return (
    <section className="rounded-xl border border-gray-200 bg-white p-5 space-y-2">
      <h2 className="font-semibold text-gray-900">Patient screen in OPD rooms</h2>
      <label className="flex items-center gap-3 text-sm text-gray-700">
        <input type="checkbox" checked={data.enabled} disabled={save.isPending}
          onChange={e => save.mutate(e.target.checked)} className="h-4 w-4" />
        Let doctors use a second display facing the patient
      </label>
      <p className="text-xs text-gray-500">
        It shows the patient's name and time in the room, and the prescription when the doctor displays it.
        A room without a second display can turn it off on its own computer, from the consultation page.
      </p>
      {save.isError && <p role="alert" className="text-xs text-red-700">Could not save the setting</p>}
    </section>
  )
}
