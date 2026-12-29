import { fromProxy } from './connectionStore'

/** What to tell the user when a request failed: the server's own reason, else that HMS was not reached, else `fallback`. */
export function serverMessage(error: unknown, fallback: string): string {
  const { response, request } = (error ?? {}) as { response?: { status: number; data?: { detail?: unknown } }; request?: unknown }
  const detail = response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (response ? fromProxy(response) : request) return `${fallback} HMS cannot be reached.`.trim()
  return fallback
}
