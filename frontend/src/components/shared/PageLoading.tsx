export const PageLoading = () => <p role="status" className="p-6 text-sm text-gray-500">Loading…</p>

/** Shown when a screen's file is gone: HMS was updated while this tab was open, or the network dropped. */
export function CannotLoad() {
  return (
    <div role="alert" className="space-y-3 p-6">
      <h1 className="text-xl font-semibold text-gray-900">This screen could not be loaded</h1>
      <p className="text-sm text-gray-600">HMS may have been updated since you opened this tab, or the connection was lost. Reload to continue.</p>
      <button type="button" onClick={() => window.location.reload()}
        className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white hover:bg-primary/90">Reload</button>
    </div>
  )
}
