import { fromProxy } from './connectionStore'

/** What to tell the user when a request failed: the server's own reason, else that HMS was not reached, else `fallback`. */
export function serverMessage(error: unknown, fallback: string): string {
  const { response, request } = (error ?? {}) as { response?: { status: number; data?: { detail?: unknown; request_id?: string } }; request?: unknown }
  const detail = response?.data?.detail
  // HMS-R027: a fault inside HMS. Say what failed, and give the code that finds it in the log.
  const code = response?.status === 500 ? response.data?.request_id?.slice(0, 8) : undefined
  if (code && fallback) return `${fallback} If it happens again, give your administrator the code ${code}.`
  if (typeof detail === 'string' && detail) return detail
  if (response ? fromProxy(response) : request) return `${fallback} HMS cannot be reached.`.trim()
  return fallback
}
