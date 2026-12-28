/** HMS-R010: the two messages that belong to no single list: HMS cannot be reached, and a save that failed. */
import { useEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { useConnection } from '@/lib/connectionStore'
import { clearWriteError, useWriteError } from '@/lib/queryClient'

export function ConnectionBanner() {
  if (!useConnection(s => s.lost)) return null
  return (
    <div role="alert" className="shrink-0 border-b border-red-300 bg-red-600 px-4 py-2 text-center text-sm font-medium text-white">
      HMS cannot be reached. What you see may be out of date, and changes are not saved.
    </div>
  )
}

/** Above dialogs, because many saves are made in one. */
export function WriteErrorNotice() {
  const message = useWriteError(s => s.message)
  const { pathname } = useLocation()
  useEffect(clearWriteError, [pathname])
  if (!message) return null
  return (
    <div role="alert" className="fixed left-1/2 top-4 z-[9998] flex max-w-lg -translate-x-1/2 items-start gap-3 rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 shadow-lg">
      <span>{message}</span>
      <button type="button" onClick={clearWriteError} className="font-medium underline">Close</button>
    </div>
  )
}
