import axios from 'axios'

export const INVALID_LOGIN_MESSAGE = 'Invalid email/username or password. Please try again.'
export const LOCKED_LOGIN_MESSAGE =
  'This account is temporarily locked after repeated failed sign-ins. Try again in 15 minutes or ask your administrator to unlock it.'

export const BUSY_LOGIN_MESSAGE =
  'Too many sign-ins from this hospital at the moment. Your password was not checked. Wait a minute and try again.'
export const UNREACHABLE_LOGIN_MESSAGE = 'HMS could not be reached. Your password was not checked. Try again in a moment.'

/** A-45: the API answers 423 while an account is locked after repeated failed sign-ins. */
export function loginErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error) && error.response?.status === 423) return LOCKED_LOGIN_MESSAGE
  if (axios.isAxiosError(error) && error.response?.status === 429) return BUSY_LOGIN_MESSAGE
  if (axios.isAxiosError(error) && (!error.response || error.response.status >= 500)) return UNREACHABLE_LOGIN_MESSAGE
  return INVALID_LOGIN_MESSAGE
}
