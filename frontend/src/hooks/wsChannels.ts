/**
 * Staff roles allowed on each WebSocket channel. Mirrors STAFF_CHANNEL_ROLES in
 * backend/app/websocket/manager.py, which is authoritative (the server refuses other roles). The client only
 * uses this to avoid opening, and retrying, a connection the server will refuse.
 */
const FRONT_DESK = ['hospital_admin', 'receptionist', 'nurse', 'doctor', 'operations_manager']

export const STAFF_CHANNEL_ROLES: Record<string, readonly string[]> = {
  'queue:update': FRONT_DESK,
  'appointment:update': FRONT_DESK,
  'visit:update': [...FRONT_DESK, 'billing_officer', 'pharmacist', 'lab_technician'],
  'pharmacy:update': ['hospital_admin', 'pharmacist', 'nurse'],
  'lab:update': ['hospital_admin', 'lab_technician', 'doctor'],
  'indent:update': ['hospital_admin', 'receptionist', 'nurse', 'doctor', 'pharmacist', 'lab_technician', 'store_manager', 'operations_manager'],
  'pos:payment': ['hospital_admin', 'receptionist', 'billing_officer'],
}

export function canSubscribe(roles: string | readonly string[], channel: string): boolean {
  return [roles].flat().some(role => (STAFF_CHANNEL_ROLES[channel] ?? []).includes(role))
}
