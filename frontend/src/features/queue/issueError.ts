/** A-10a: what the reception token dialogs show when issuing or moving a token fails. */
export type IssueError =
  | { kind: 'session_full'; message: string }   // A-09: walk-in refused; an override reason lets it through
  | { kind: 'open_visit'; message: string }     // HMS-R012: a second open visit needs a reason
  | { kind: 'error'; message: string }

const GENERIC = 'Could not issue the token. Please try again.'

export function issueErrorFrom(error: unknown, generic = GENERIC): IssueError {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })?.response
  const detail = response?.data?.detail
  if (response?.status === 409 && detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const { code, message } = detail as { code?: unknown; message?: unknown }
    if (code === 'walkin_session_full') {
      return { kind: 'session_full', message: typeof message === 'string' && message ? message : 'The doctor’s session is full.' }
    }
    if (code === 'open_visit_exists') {
      return { kind: 'open_visit', message: typeof message === 'string' && message ? message : 'This patient already has an open visit today.' }
    }
  }
  if (typeof detail === 'string' && detail) return { kind: 'error', message: detail }
  return { kind: 'error', message: generic }
}
