import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import { masterDataService } from '@/services/masterDataService'
import { purchaseOrderService } from '@/services/purchaseOrderService'
import PurchaseOrderPage from './PurchaseOrderPage'

vi.mock('@/services/masterDataService', () => ({ masterDataService: { listSuppliers: vi.fn(), listMedicineProducts: vi.fn() } }))
vi.mock('@/services/purchaseOrderService', () => ({ purchaseOrderService: { list: vi.fn(), create: vi.fn(), submit: vi.fn(), approve: vi.fn(), send: vi.fn(), cancel: vi.fn() } }))

const open = (role: string) => {
  useAuthStore.setState({ user: { id: 'u', role } as never })
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><PurchaseOrderPage /></MemoryRouter></QueryClientProvider>)
}

beforeEach(() => {
  vi.mocked(purchaseOrderService.list).mockResolvedValue([{ id: 'po1', po_number: 'PO-1', supplier_id: 's1', status: 'SUBMITTED', total_amount: '10', items: [] }] as never)
  vi.mocked(purchaseOrderService.create).mockResolvedValue({} as never)
  vi.mocked(masterDataService.listSuppliers).mockResolvedValue([{ id: 's1', supplier_code: 'S1', supplier_name: 'Supplier One', is_active: true }])
  vi.mocked(masterDataService.listMedicineProducts).mockResolvedValue([{ id: 'p1', code: 'DOLO', brand_name: 'Dolo', strength: '500', is_active: true }] as never)
})
afterEach(() => { cleanup(); vi.clearAllMocks(); useAuthStore.setState({ user: null }) })

it('a store manager searches a medicine and raises an order, and is not offered Approve', async () => {
  open('store_manager')
  await screen.findByRole('option', { name: 'DOLO · Dolo 500' })
  fireEvent.change(screen.getByLabelText('Find a medicine'), { target: { value: 'dolo' } })
  await waitFor(() => expect(masterDataService.listMedicineProducts).toHaveBeenLastCalledWith('dolo'))
  fireEvent.change(screen.getByLabelText('Supplier'), { target: { value: 's1' } })
  fireEvent.change(screen.getByLabelText('Product'), { target: { value: 'p1' } })
  fireEvent.change(screen.getByPlaceholderText('Qty'), { target: { value: '10' } })
  fireEvent.change(screen.getByPlaceholderText('Price'), { target: { value: '2.5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Add item' }))
  fireEvent.click(screen.getByRole('button', { name: 'Create draft PO' }))
  await waitFor(() => expect(purchaseOrderService.create).toHaveBeenCalledWith(expect.objectContaining({
    supplier_id: 's1', items: [{ medicine_product_id: 'p1', ordered_quantity: 10, unit_of_measure: 'unit', unit_purchase_price: 2.5, gst_percent: 12 }] })))
  expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
})

it('the hospital admin is offered Approve', async () => {
  open('hospital_admin')
  expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument()
})

it('says that the medicines could not be loaded instead of showing an empty list', async () => {
  vi.mocked(masterDataService.listMedicineProducts).mockRejectedValue({ response: { status: 500 } })
  open('store_manager')
  expect(await screen.findByRole('alert')).toHaveTextContent('The medicines could not be loaded')
})

it('a monitoring role does not ask for the medicine list it may not read', async () => {
  open('operations_manager')
  await screen.findByText('PO-1')
  expect(masterDataService.listMedicineProducts).not.toHaveBeenCalled()
})
