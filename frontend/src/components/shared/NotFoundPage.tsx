import { Link, useLocation } from 'react-router-dom'

/** HMS-R040: an address that no screen has. It used to open the home page without a word. */
export default function NotFoundPage() {
  const { pathname } = useLocation()
  return (
    <div className="space-y-3 p-6">
      <h1 className="text-2xl font-semibold text-gray-900">Page not found</h1>
      <p className="break-all text-sm text-gray-600">There is no HMS screen at {pathname}. The link may be old or mistyped.</p>
      <Link to="/" className="inline-block rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white hover:bg-primary/90">Go to my home page</Link>
    </div>
  )
}
