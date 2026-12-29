import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import ListTable from './ListTable'

afterEach(cleanup)

const rows = (status: string) => (
  <>
    <thead><tr><th>Token</th><th>Status</th><th>Actions</th></tr></thead>
    <tbody>
      <tr><td>12</td><td>{status}</td><td><button>Edit</button></td></tr>
      <tr><td colSpan={3}>Nothing more</td></tr>
    </tbody>
  </>
)

describe('ListTable (HMS-R032)', () => {
  it('labels each cell from its heading, so a card can be read without the headings', () => {
    render(<ListTable actions>{rows('Waiting')}</ListTable>)
    expect(screen.getByText('12')).toHaveAttribute('data-label', 'Token')
    expect(screen.getByText('Waiting')).toHaveAttribute('data-label', 'Status')
    expect(screen.getByRole('button', { name: 'Edit' }).closest('td')).toHaveAttribute('data-label', '')
    expect(screen.getByText('Nothing more')).toHaveAttribute('data-label', '')
  })

  it('stays a table for a screen reader, also for rows that arrive later', () => {
    const { rerender } = render(<ListTable>{rows('Waiting')}</ListTable>)
    rerender(<ListTable>{<><thead><tr><th>Name</th></tr></thead><tbody><tr><td>New row</td></tr></tbody></>}</ListTable>)
    expect(within(screen.getByRole('table')).getByRole('cell', { name: 'New row' })).toHaveAttribute('data-label', 'Name')
  })

  it('leaves grids of figures as they are', () => {
    render(<ListTable cards={false}>{rows('Waiting')}</ListTable>)
    expect(screen.getByRole('table')).not.toHaveClass('list-table-cards')
  })
})
