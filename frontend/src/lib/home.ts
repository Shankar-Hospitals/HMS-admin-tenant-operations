/** HMS-R038: the screen each role starts on. The first one the hospital's plan includes; never one the role may not open. */
const HOMES: Record<string, [path: string, feature?: string][]> = {
  receptionist: [['/queue', 'opd_queue'], ['/appointments', 'appointments'], ['/patients']],
  nurse: [['/nurse/vitals', 'vitals'], ['/queue', 'opd_queue'], ['/patients']],
  doctor: [['/doctor/consultation']],
  pharmacist: [['/pharmacy', 'pharmacy'], ['/indent']],
  lab_technician: [['/lab', 'lab'], ['/indent']],
  billing_officer: [['/billing', 'billing'], ['/reports/mis']],
  store_manager: [['/pharmacy/dashboard?view=alerts', 'pharmacy'], ['/indent']],
  auditor: [['/pharmacy/inventory-counts', 'pharmacy']],
  super_admin: [['/super/hospitals']],
}

/** The main role comes first (HMS-R069). null: the role's home is the dashboard itself (hospital admin, operations manager) or it has no screens. */
export function homePath(roles: string | readonly string[], hasFeature: (key: string) => boolean): string | null {
  return [roles].flat().flatMap(role => HOMES[role] ?? []).find(([, feature]) => !feature || hasFeature(feature))?.[0] ?? null
}
