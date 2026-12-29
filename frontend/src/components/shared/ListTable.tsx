import { useLayoutEffect, useRef, type TableHTMLAttributes } from 'react'

interface Props extends TableHTMLAttributes<HTMLTableElement> {
  /** The last column holds the row's buttons: it stays in view while the rest scrolls. */
  actions?: boolean
  /** Below 1024 px each row becomes a card. Turn off for grids of figures, which scroll instead. */
  cards?: boolean
}

/**
 * The one table for lists (HMS-R032). It never hides a column: wide screens scroll it sideways with
 * the action column fixed, and tablets and phones get one card per row, labelled from the headings.
 * Write the rows as in a plain <table>. The styles are in index.css under "list-table".
 */
export default function ListTable({ actions = false, cards = true, className, children, ...rest }: Props) {
  const ref = useRef<HTMLTableElement>(null)

  useLayoutEffect(() => {
    const table = ref.current
    if (!table || !cards) return
    const labels = [...(table.tHead?.rows[0]?.cells ?? [])].map(th => th.textContent?.trim() ?? '')
    const set = (el: Element, name: string, value: string) => { if (el.getAttribute(name) !== value) el.setAttribute(name, value) }
    // Laid out as blocks a table loses its meaning for screen readers, so it is stated.
    set(table, 'role', 'table')
    for (const section of [table.tHead, ...table.tBodies]) if (section) set(section, 'role', 'rowgroup')
    for (const row of table.rows) {
      set(row, 'role', 'row')
      let column = 0
      for (const cell of row.cells) {
        set(cell, 'role', cell.tagName === 'TH' ? (cell.scope === 'row' ? 'rowheader' : 'columnheader') : 'cell')
        const label = cell.colSpan > 1 || /^actions?$/i.test(labels[column] ?? '') ? '' : labels[column] ?? ''
        if (cell.tagName === 'TD') set(cell, 'data-label', label)
        column += cell.colSpan
      }
    }
  })

  return (
    <div className="overflow-x-auto">
      <table ref={ref} className={['list-table', cards && 'list-table-cards', actions && 'list-table-actions', className].filter(Boolean).join(' ')} {...rest}>
        {children}
      </table>
    </div>
  )
}
