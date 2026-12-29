/**
 * HMS-R010: every worklist says which of these it is: loading, could not be loaded, really empty, or possibly out of date.
 * `list` is a useQuery or useWorklist result.
 */
import type { ReactNode } from 'react'

interface LoadState { isLoading: boolean; isError: boolean; error?: unknown; refetch: () => unknown }

function Retry({ list }: { list: LoadState }) {
  return <button type="button" onClick={() => { void list.refetch() }} className="font-medium underline">Try again</button>
}

/** Above rows that are still shown although the latest refresh failed. ListState shows it by itself. */
export function StaleNote({ list }: { list: LoadState }) {
  if (!list.isError) return null
  return (
    <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
      This list could not be refreshed and may be out of date. <Retry list={list} />
    </p>
  )
}

export default function ListState({ list, isEmpty, empty, what = 'This list', children }: {
  list: LoadState
  isEmpty: boolean
  /** Shown only when the server answered and there is nothing. */
  empty: ReactNode
  /** Names the list where no heading does. */
  what?: string
  children?: ReactNode
}) {
  if (isEmpty && list.isError) {
    const refused = (list.error as { response?: { status?: number } } | null | undefined)?.response?.status === 403
    return (
      <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-6 text-center text-sm text-red-700">
        {refused ? 'Your role may not see this list.' : <>{what} could not be loaded. <Retry list={list} /></>}
      </p>
    )
  }
  if (isEmpty && list.isLoading) return <p role="status" className="px-4 py-6 text-center text-sm text-gray-500">Loading…</p>
  if (isEmpty) return <>{empty}</>
  return <><StaleNote list={list} />{children}</>
}
