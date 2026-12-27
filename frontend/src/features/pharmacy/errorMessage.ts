/** The server's own explanation when it sent one, otherwise the fallback. */
export function errorMessage(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  return error instanceof Error && !('response' in error) ? error.message : fallback
}
