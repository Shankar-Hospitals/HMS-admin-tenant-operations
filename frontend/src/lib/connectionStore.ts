import { create } from 'zustand'

/** HMS-R010: whether the last request reached the server. Set by apiClient, shown by ConnectionBanner. */
export const useConnection = create<{ lost: boolean }>(() => ({ lost: false }))

export function noteReached() {
  if (useConnection.getState().lost) useConnection.setState({ lost: false })
}

/** nginx answers 502 to 504 with its own page when HMS is down; the Vite server answers 500 with nothing in it. */
export const fromProxy = ({ status, data }: { status: number; data?: unknown }) =>
  (status === 500 && !data) || ([502, 503, 504].includes(status) && !(data as { detail?: unknown } | undefined)?.detail)

/** A request that got no answer from HMS: no response at all, or only the web server's own "nobody is there" page. */
export function noteFailure(error: { code?: string; response?: { status: number; data?: unknown } }) {
  if (error.code === 'ERR_CANCELED') return
  const { response } = error
  if (response && !fromProxy(response)) noteReached()
  else useConnection.setState({ lost: true })
}
