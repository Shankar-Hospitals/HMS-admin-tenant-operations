import axios from 'axios'

export const INVALID_LOGIN_MESSAGE = 'Invalid email/username or password. Please try again.'
export const LOCKED_LOGIN_MESSAGE =
  'This account is temporarily locked after repeated failed sign-ins. Try again in 15 minutes or ask your administrator to unlock it.'

/** A-45: the API answers 423 while an account is locked after repeated failed sign-ins. */
export function loginErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error) && error.response?.status === 423) return LOCKED_LOGIN_MESSAGE
  return INVALID_LOGIN_MESSAGE
}
