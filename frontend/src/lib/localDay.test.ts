import { afterEach, describe, expect, it, vi } from 'vitest'
import { localDay } from './localDay'

describe('localDay (HMS-R028)', () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.useRealTimers() })

  it.each([['2026-12-31T18:29:00Z', '2026-12-31'], ['2026-12-31T18:31:00Z', '2027-01-01'], ['2026-12-31T23:59:00Z', '2027-01-01']])(
    'at %s it is %s in India', (moment, day) => {
      vi.stubEnv('TZ', 'Asia/Kolkata')
      vi.useFakeTimers({ now: new Date(moment) })
      expect(localDay()).toBe(day)
    })
})
