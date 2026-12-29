import type { ReactNode } from 'react'

/** HMS-R039: the title of a page, a line that explains it, and its main buttons. */
export default function PageHeader({ title, note, children }: { title: ReactNode; note?: ReactNode; children?: ReactNode }) {
  const heading = (
    <div className="min-w-0">
      <h1 className="text-2xl font-semibold text-gray-900">{title}</h1>
      {note && <p className="mt-1 text-sm text-gray-600">{note}</p>}
    </div>
  )
  if (!children) return heading
  return <header className="flex flex-wrap items-start justify-between gap-3">{heading}<div className="flex flex-wrap items-center gap-2">{children}</div></header>
}
