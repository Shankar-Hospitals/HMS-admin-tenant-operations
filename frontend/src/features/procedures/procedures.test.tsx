import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ProcedureNurseQueue, ProcedureOrderPanel, ProceduresToBill } from './ProcedurePanels'
import { procedureService, type ProcedureOrder } from '@/services/procedureService'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/procedureService', () => ({
  procedureService: {
    options: vi.fn(), forVisit: vi.fn(), pending: vi.fn(), order: vi.fn(), bill: vi.fn(), decline: vi.fn(),
    done: vi.fn(), cancel: vi.fn(),
  },
}))
const svc = vi.mocked(procedureService)

const base: ProcedureOrder = {
  id: 'o1', visit_id: 'v1', patient_id: 'p1', service_id: 's1', service_name: 'Dressing', qty: '1', unit_price: '200.00',
  status: 'ORDERED', billing_status: 'UNBILLED', ordered_at: '2026-12-24T08:00:00Z', urgent: false, paid: false,
  patient_name: 'Test Patient', uhid: 'UH-1',
}

function wrap(ui: React.ReactElement) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
}

beforeEach(() => { vi.clearAllMocks() })
afterEach(cleanup)

describe('ProcedureOrderPanel', () => {
  it('orders a priced procedure and says ordering adds no charge', async () => {
    svc.options.mockResolvedValue([
      { service_id: 's1', code: 'DRS', name: 'Dressing', price: '200.00', gst_rate: '18' },
      { service_id: 's2', code: 'NOP', name: 'Suturing', price: null, gst_rate: '18' },
    ])
    svc.forVisit.mockResolvedValue([])
    svc.order.mockResolvedValue(base)
    wrap(<ProcedureOrderPanel visitId="v1" />)
    expect(screen.getByText(/Ordering adds no charge/)).toBeTruthy()
    await screen.findByRole('option', { name: /Dressing · ₹200.00/ })
    expect((screen.getByRole('option', { name: /Suturing \(no price set\)/ }) as HTMLOptionElement).disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Procedure'), { target: { value: 's1' } })
    fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Order' }))
    await waitFor(() => expect(svc.order).toHaveBeenCalledWith({ visit_id: 'v1', service_id: 's1', qty: 2, notes: undefined }))
  })
})

describe('ProceduresToBill', () => {
  it('bills or records a decline with a reason', async () => {
    svc.pending.mockResolvedValue([base])
    svc.bill.mockResolvedValue({ ...base, billing_status: 'BILLED' })
    svc.decline.mockResolvedValue({ ...base, billing_status: 'DECLINED', status: 'CANCELLED' })
    wrap(<ProceduresToBill />)
    await screen.findByText(/Dressing × 1/)
    expect(svc.pending).toHaveBeenCalledWith('billing')
    fireEvent.click(screen.getByRole('button', { name: 'Add to bill' }))
    await waitFor(() => expect(svc.bill).toHaveBeenCalledWith('o1'))
    fireEvent.click(screen.getByRole('button', { name: 'Patient declines' }))
    const confirm = screen.getByRole('button', { name: 'Confirm decline' }) as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Reason: Patient declines'), { target: { value: 'not today' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(svc.decline).toHaveBeenCalledWith('o1', 'not today'))
  })

  it('a procedure already done urgently can only be billed', async () => {
    svc.pending.mockResolvedValue([{ ...base, status: 'DONE', urgent: true }])
    wrap(<ProceduresToBill />)
    await screen.findByText('Done urgently')
    expect(screen.queryByRole('button', { name: 'Patient declines' })).toBeNull()
  })
})

describe('ProcedureNurseQueue', () => {
  it('waits for payment unless marked urgent with a reason', async () => {
    svc.pending.mockResolvedValue([base])
    svc.done.mockResolvedValue({ ...base, status: 'DONE', urgent: true })
    wrap(<ProcedureNurseQueue />)
    await screen.findByText('Awaiting payment')
    expect(screen.queryByRole('button', { name: 'Mark done' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Urgent: do now' }))
    fireEvent.change(screen.getByLabelText('Why it is urgent'), { target: { value: 'active bleeding' } })
    fireEvent.click(screen.getByRole('button', { name: 'Done, bill later' }))
    await waitFor(() => expect(svc.done).toHaveBeenCalledWith('o1', { urgent: true, urgent_reason: 'active bleeding' }))
  })

  it('a paid procedure can be marked done', async () => {
    svc.pending.mockResolvedValue([{ ...base, billing_status: 'BILLED', paid: true }])
    svc.done.mockResolvedValue({ ...base, status: 'DONE' })
    wrap(<ProcedureNurseQueue />)
    fireEvent.click(await screen.findByRole('button', { name: 'Mark done' }))
    await waitFor(() => expect(svc.done).toHaveBeenCalledWith('o1', {}))
  })
})
