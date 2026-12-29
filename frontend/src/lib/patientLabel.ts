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

/** Some patients use one name (HMS-R036), so there may be no last name. */
export const fullName = ({ first_name, last_name }: { first_name: string; last_name?: string | null }) =>
  [first_name, last_name].filter(Boolean).join(' ')

/** What was typed in a patient search, carried into the registration form: a phone number or a name. */
export const prefillFrom = (search: string) => {
  const text = search.trim()
  return /^\+?\d/.test(text) ? { prefillPhone: text.replace(/\D/g, '').slice(0, 15) } : /\d/.test(text) ? {} : { prefillName: text }
}
