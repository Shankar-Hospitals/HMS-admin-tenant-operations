import { describe, expect, it } from 'vitest'
import { serverMessage } from './serverMessage'

const answer = (status: number, data: unknown) => ({ response: { status, data } })

describe('serverMessage', () => {
  it('gives the server\'s own reason for a refusal', () => {
    expect(serverMessage(answer(409, { detail: 'The slot is full.' }), 'Not booked.')).toBe('The slot is full.')
  })

  it('says what failed and gives the code of a fault (HMS-R027)', () => {
    const fault = answer(500, { detail: 'HMS had a fault', request_id: '1f66a057-3ee0-449f-b0ed-dd2e1154ea05' })
    expect(serverMessage(fault, 'Not booked.')).toBe('Not booked. If it happens again, give your administrator the code 1f66a057.')
    expect(serverMessage(fault, '')).toBe('HMS had a fault')
    expect(serverMessage(answer(500, { detail: 'Could not save vitals' }), 'Not saved.')).toBe('Could not save vitals')
  })
})
