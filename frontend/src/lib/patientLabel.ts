import type { UUID } from '@/types/common'

/** HMS-R034: what staff screens know about who a patient is. The server sends the same fields with every list. */
export interface PatientLabel {
  patient_name?: string | null
  uhid?: string | null
  patient_age?: string | null      // "34 y", "7 m" or "12 d"
  patient_gender?: string | null
  token_no?: number | null
  priority?: string | null
  patient_id?: UUID | null
}

const GENDER: Record<string, string> = { male: 'Male', female: 'Female', other: 'Other' }

/** "SSSH-00012 · 34 y · Female": what tells two patients with one name apart. */
export function identityText({ uhid, patient_age, patient_gender }: PatientLabel): string {
  const gender = patient_gender ? GENDER[patient_gender.toLowerCase()] ?? patient_gender : null
  return [uhid, patient_age, gender].filter(Boolean).join(' · ')
}
