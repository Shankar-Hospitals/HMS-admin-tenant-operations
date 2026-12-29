import { AxiosError, AxiosHeaders } from 'axios'
import { describe, expect, it } from 'vitest'
import { BUSY_LOGIN_MESSAGE, INVALID_LOGIN_MESSAGE, UNREACHABLE_LOGIN_MESSAGE, LOCKED_LOGIN_MESSAGE, loginErrorMessage } from './loginError'

function axiosError(status: number): AxiosError {
  const headers = new AxiosHeaders()
  return new AxiosError('failed', 'ERR_BAD_REQUEST', { headers }, undefined, {
    status, statusText: '', headers: {}, config: { headers }, data: {},
  })
}

describe('loginErrorMessage', () => {
  it('explains a locked account (423)', () => {
    expect(loginErrorMessage(axiosError(423))).toBe(LOCKED_LOGIN_MESSAGE)
  })

  it('keeps the generic message for wrong credentials and other errors', () => {
    expect(loginErrorMessage(axiosError(401))).toBe(INVALID_LOGIN_MESSAGE)
    expect(loginErrorMessage(new Error('network'))).toBe(INVALID_LOGIN_MESSAGE)
  })

  it('does not blame the password when it was never checked (HMS-R025)', () => {
    expect(loginErrorMessage(axiosError(429))).toBe(BUSY_LOGIN_MESSAGE)
    expect(loginErrorMessage(axiosError(502))).toBe(UNREACHABLE_LOGIN_MESSAGE)
    expect(loginErrorMessage(new AxiosError('Network Error'))).toBe(UNREACHABLE_LOGIN_MESSAGE)
  })
})
