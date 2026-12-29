import { describe, expect, it } from 'vitest'
import { canMarkNoShow, canUndoNoShow } from './appointmentActions'

const now = new Date(2026, 11, 2, 12, 0)
const at = (h: number, dayOffset = 0) => new Date(2026, 11, 2 + dayOffset, h, 0).toISOString()

describe('canMarkNoShow', () => {
  it('only for scheduled or confirmed appointments whose time has passed', () => {
    expect(canMarkNoShow({ status: 'scheduled', slot_time: at(10) }, now)).toBe(true)
    expect(canMarkNoShow({ status: 'confirmed', slot_time: at(10) }, now)).toBe(true)
    expect(canMarkNoShow({ status: 'scheduled', slot_time: at(14) }, now)).toBe(false)
    for (const status of ['checked_in', 'completed', 'cancelled', 'no_show'] as const) {
      expect(canMarkNoShow({ status, slot_time: at(10) }, now)).toBe(false)
    }
  })
})

describe('canUndoNoShow', () => {
  it('only for hospital admins, on the same day', () => {
    expect(canUndoNoShow({ status: 'no_show', slot_time: at(10) }, true, now)).toBe(true)
    expect(canUndoNoShow({ status: 'no_show', slot_time: at(10) }, false, now)).toBe(false)
    expect(canUndoNoShow({ status: 'no_show', slot_time: at(10, -1) }, true, now)).toBe(false)
    expect(canUndoNoShow({ status: 'scheduled', slot_time: at(10) }, true, now)).toBe(false)
  })
})
