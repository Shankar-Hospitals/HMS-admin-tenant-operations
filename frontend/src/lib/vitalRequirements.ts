/** HMS-R037: which vitals a department asks for. The server decides (vital_requirements.py); this mirrors its names. */
export type VitalLevel = 'required' | 'optional' | 'hidden'

/** Measurements may be "not taken" with a reason; the fields each one fills. */
export const MEASUREMENTS = {
  blood_pressure: { label: 'Blood Pressure', fields: ['bp_systolic', 'bp_diastolic'] },
  temperature: { label: 'Temperature', fields: ['temperature'] },
  spo2: { label: 'SpO2', fields: ['spo2'] },
  pulse: { label: 'Pulse', fields: ['pulse'] },
  respiratory_rate: { label: 'Respiratory Rate', fields: ['respiratory_rate'] },
  weight: { label: 'Weight', fields: ['weight'] },
  height: { label: 'Height', fields: ['height'] },
  blood_glucose: { label: 'Blood Glucose', fields: ['blood_glucose'] },
  pain_score: { label: 'Pain Score', fields: ['pain_score'] },
} as const
export const OBSERVATIONS = {
  chief_complaint: { label: 'Chief Complaint', fields: ['chief_complaint'] },
  general_condition: { label: 'General Condition', fields: ['general_condition'] },
  level_of_consciousness: { label: 'Level of Consciousness', fields: ['level_of_consciousness'] },
  nurse_notes: { label: 'Nurse Notes', fields: ['nurse_notes'] },
} as const
export const ALL_VITALS = { ...MEASUREMENTS, ...OBSERVATIONS }

export type Measurement = keyof typeof MEASUREMENTS
export type VitalName = keyof typeof ALL_VITALS
export type VitalLevels = Record<VitalName, VitalLevel>

export const VITAL_NAMES = Object.keys(ALL_VITALS) as VitalName[]
export const isMeasurement = (vital: VitalName): vital is Measurement => vital in MEASUREMENTS
export const ALL_REQUIRED = Object.fromEntries(VITAL_NAMES.map(v => [v, 'required'])) as VitalLevels

export const NOT_TAKEN_REASONS = ['Patient refused', 'Could not be measured', 'Equipment not available']

export interface VitalRule {
  department_id: string | null
  age_from: number | null
  /** Not included: 12 means under 12. */
  age_to: number | null
  levels: Partial<VitalLevels>
}
