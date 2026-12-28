import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import LoadMore from '@/components/shared/LoadMore'
import { useWorklist, WORKLIST_PAGE_SIZE } from './useWorklist'

const rows = (from: number, count: number) => Array.from({ length: count }, (_, i) => ({ id: `row-${from + i}` }))
const fetchPage = vi.fn()

function List() {
  const list = useWorklist<{ id: string }>(['list'], fetchPage)
  return <><p>{list.items.length} rows</p><LoadMore list={list} label="Load older" /></>
}
const show = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><List /></QueryClientProvider>,
)

afterEach(() => { cleanup(); fetchPage.mockReset() })

it('loads one page, then the next on request, and shows a row that moved between pages once', async () => {
  fetchPage.mockResolvedValueOnce(rows(0, WORKLIST_PAGE_SIZE)).mockResolvedValueOnce(rows(WORKLIST_PAGE_SIZE - 1, 5))
  show()
  await screen.findByText('100 rows')
  expect(fetchPage).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
  await screen.findByText('104 rows')
  expect(fetchPage).toHaveBeenLastCalledWith({ page: 2, page_size: WORKLIST_PAGE_SIZE })
  await waitFor(() => expect(screen.queryByRole('button')).not.toBeInTheDocument())
})

it('offers nothing more when the first page is not full', async () => {
  fetchPage.mockResolvedValue(rows(0, 3))
  show()
  await screen.findByText('3 rows')
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})
