/** Button under a worklist that has more rows on the server (see useWorklist). */
export default function LoadMore({ list, label }: { list: { hasMore: boolean; loadMore: () => void; isLoadingMore: boolean }; label: string }) {
  if (!list.hasMore) return null
  return (
    <button type="button" onClick={list.loadMore} disabled={list.isLoadingMore}
      className="w-full rounded-lg border border-gray-300 bg-white py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50">
      {list.isLoadingMore ? 'Loading…' : label}
    </button>
  )
}
