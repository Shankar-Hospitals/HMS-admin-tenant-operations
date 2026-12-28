import { MutationCache, QueryClient } from '@tanstack/react-query'
import { create } from 'zustand'
import { serverMessage } from './serverMessage'

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: {
      /** Set on a save that has no error text of its own on the page: "The order was not cancelled." */
      failed?: string
    }
  }
}

/** The one failed save that is on screen (HMS-R010), shown by WriteErrorNotice. */
export const useWriteError = create<{ message: string }>(() => ({ message: '' }))
export const clearWriteError = () => useWriteError.setState({ message: '' })

export function createQueryClient() {
  return new QueryClient({
    mutationCache: new MutationCache({
      onMutate: clearWriteError,
      onError: (error, _variables, _context, mutation) => {
        const failed = mutation.meta?.failed
        if (!failed) return
        const reason = serverMessage(error, '')
        useWriteError.setState({ message: [failed, reason.trim()].filter(Boolean).join(' ') })
      },
    }),
    defaultOptions: {
      // 'always': without a network a request fails and says so. The default would wait silently for the network, and
      // the page would show an empty list or "Saving…" until then.
      queries: { staleTime: 1000 * 30, retry: 1, networkMode: 'always' },
      mutations: { networkMode: 'always' },
    },
  })
}
