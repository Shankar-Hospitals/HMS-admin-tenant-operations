import { useCallback, useMemo } from 'react'
import { useInfiniteQuery, type QueryKey } from '@tanstack/react-query'

/** HMS-R004: the server answers with one page of today's work plus older open work, today's first. */
export const WORKLIST_PAGE_SIZE = 100

/** A list that starts with the first page and grows on request. Refreshing reloads the pages already shown. */
export function useWorklist<T extends { id: string }>(
  queryKey: QueryKey,
  fetchPage: (paging: { page: number; page_size: number }) => Promise<T[]>,
  options: { refetchInterval?: number; staleTime?: number } = {},
) {
  const { data, hasNextPage, fetchNextPage, isFetchingNextPage, refetch, isLoading, isError } = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage({ page: pageParam, page_size: WORKLIST_PAGE_SIZE }),
    initialPageParam: 1,
    getNextPageParam: (lastPage, pages) => lastPage.length < WORKLIST_PAGE_SIZE ? undefined : pages.length + 1,
    ...options,
  })
  // A row can move to another page between two requests, so it may arrive twice.
  const items = useMemo(() => [...new Map((data?.pages.flat() ?? []).map(item => [item.id, item])).values()], [data])
  const loadMore = useCallback(() => { void fetchNextPage() }, [fetchNextPage])
  return { items, hasMore: hasNextPage, loadMore, isLoadingMore: isFetchingNextPage, refetch, isLoading, isError }
}

export function LoadMore({ list, label }: { list: { hasMore: boolean; loadMore: () => void; isLoadingMore: boolean }; label: string }) {
  if (!list.hasMore) return null
  return (
    <button type="button" onClick={list.loadMore} disabled={list.isLoadingMore}
      className="w-full rounded-lg border border-gray-300 bg-white py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50">
      {list.isLoadingMore ? 'Loading…' : label}
    </button>
  )
}
