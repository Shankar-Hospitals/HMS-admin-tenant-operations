import { expect, it } from 'vitest'
import { statusText } from './statuses'
import { isOpenVisit, visitStatus, wasSeen } from './visitStatus'

it('reads the server\'s names and the old ones the same way (HMS-R031)', () => {
  for (const status of ['CLOSED', 'closed', 'CONSULTATION_COMPLETED', 'dispatched_lab', 'dispatched_both', 'billing_pending', 'prescription_done']) {
    expect([status, statusText('visit', visitStatus(status)), wasSeen(status), isOpenVisit(status)]).toEqual([status, 'Completed', true, false])
  }
  for (const status of ['REGISTERED', 'registered', 'WAITING_FOR_NURSE', 'IN_PRE_VITAL', 'vitals_done', 'IN_CONSULTATION']) {
    expect([status, wasSeen(status), isOpenVisit(status)]).toEqual([status, false, true])
  }
  expect([statusText('visit', 'CANCELLED'), wasSeen('CANCELLED'), isOpenVisit('CANCELLED')]).toEqual(['Cancelled', false, false])
  expect(statusText('visit', visitStatus('something_new'))).toBe('Something new')
})
