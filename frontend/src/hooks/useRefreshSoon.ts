import { useCallback, useEffect, useRef } from 'react'

const SHORTEST_MS = 200
const LONGEST_MS = 2_500

/**
 * For refreshing a list on a live update (HMS-R005). One action in the hospital reaches every open page at the same
 * moment, often as two or three messages. Each page waits a short random time and then refreshes once, so 50 pages
 * do not ask the server for everything in the same instant.
 */
export function useRefreshSoon(refresh: () => void): () => void {
  const latest = useRef(refresh)
  latest.current = refresh
  const timer = useRef<ReturnType<typeof setTimeout>>()

  useEffect(() => () => { clearTimeout(timer.current); timer.current = undefined }, [])

  return useCallback(() => {
    if (timer.current !== undefined) return
    timer.current = setTimeout(() => {
      timer.current = undefined
      latest.current()
    }, SHORTEST_MS + Math.random() * (LONGEST_MS - SHORTEST_MS))
  }, [])
}
