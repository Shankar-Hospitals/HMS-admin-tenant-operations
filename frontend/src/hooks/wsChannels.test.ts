import { describe, expect, it } from 'vitest'
import { STAFF_CHANNEL_ROLES, canSubscribe } from './wsChannels'

describe('WebSocket channel roles (mirror of the backend)', () => {
  it('covers the backend channels', () => {
    expect(Object.keys(STAFF_CHANNEL_ROLES).sort()).toEqual(
      ['appointment:update', 'indent:update', 'lab:update', 'pharmacy:update', 'pos:payment', 'queue:update', 'visit:update'],
    )
  })

  it('keeps payments to front desk and billing', () => {
    expect(canSubscribe('receptionist', 'pos:payment')).toBe(true)
    expect(canSubscribe('billing_officer', 'pos:payment')).toBe(true)
    for (const role of ['operations_manager', 'nurse', 'doctor', 'pharmacist', 'store_manager']) {
      expect(canSubscribe(role, 'pos:payment')).toBe(false)
    }
  })

  it('lets each page subscriber use its channels', () => {
    expect(canSubscribe('nurse', 'queue:update')).toBe(true)
    expect(canSubscribe('nurse', 'pharmacy:update')).toBe(true)
    expect(canSubscribe('pharmacist', 'visit:update')).toBe(true)
    expect(canSubscribe('lab_technician', 'lab:update')).toBe(true)
    expect(canSubscribe('doctor', 'lab:update')).toBe(true)
    expect(canSubscribe('operations_manager', 'queue:update')).toBe(true)
    expect(canSubscribe('operations_manager', 'lab:update')).toBe(false)
    expect(canSubscribe([], 'queue:update')).toBe(false)
    expect(canSubscribe(['store_manager', 'billing_officer'], 'pos:payment')).toBe(true)   // HMS-R069: any of the roles
  })
})
