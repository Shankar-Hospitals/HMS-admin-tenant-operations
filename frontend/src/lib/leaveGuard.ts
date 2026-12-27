/** A-63: saves unfinished work before the user leaves a page. */
import { useEffect, useRef } from 'react'
import { useBlocker } from 'react-router-dom'
import { useAuthStore } from '@/features/auth/authStore'

interface Guard {
  hasUnsaved: () => boolean
  /** Saves the work; false when it could not be saved and the user should stay. The page says why. */
  save: () => Promise<boolean>
}

let current: Guard | null = null

/** For leaving without a page change, such as signing out: false when the user should stay. */
export async function mayLeave(): Promise<boolean> {
  return current?.hasUnsaved() ? current.save() : true
}

/** Menu, links and the Back button wait for the save. Closing or reloading the tab asks first, and saves meanwhile. */
export function useLeaveGuard(guard: Guard) {
  const latest = useRef(guard)
  useEffect(() => { latest.current = guard })

  // Without a session nothing can be saved, and the sign-in page must stay reachable.
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    currentLocation.pathname !== nextLocation.pathname
    && !!useAuthStore.getState().accessToken
    && latest.current.hasUnsaved())

  useEffect(() => {
    if (blocker.state !== 'blocked') return
    let superseded = false   // another link was clicked while saving: only the last one is followed
    void latest.current.save().then(saved => {
      if (superseded) return
      if (saved) blocker.proceed()
      else blocker.reset()
    })
    return () => { superseded = true }
  }, [blocker])

  useEffect(() => {
    const own: Guard = { hasUnsaved: () => latest.current.hasUnsaved(), save: () => latest.current.save() }
    current = own
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!useAuthStore.getState().accessToken || !own.hasUnsaved()) return
      event.preventDefault()   // the browser's own "Leave site?" question
      void own.save()
    }
    window.addEventListener('beforeunload', beforeUnload)
    return () => {
      window.removeEventListener('beforeunload', beforeUnload)
      if (current === own) current = null
    }
  }, [])
}
