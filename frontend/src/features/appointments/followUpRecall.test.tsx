import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import FollowUpRecallPage from './FollowUpRecallPage'
import { followUpRecallService, type RecallItem } from '@/services/followUpRecallService'

vi.mock('@/services/followUpRecallService', () => ({ followUpRecallService: { list: vi.fn(), record: vi.fn() } }))
const svc = vi.mocked(followUpRecallService)

const row = (id: string, doctor: string, extra: Partial<RecallItem> = {}): RecallItem => ({
  consultation_id: id, visit_id: 'v', patient_id: 'p', uhid: `UH-${id}`, patient_name: 'Test Patient', phone: '9000000000',
  doctor_name: doctor, follow_up_date: '2026-12-20', days_overdue: 4, attempts: 0, ...extra,
})

function wrap() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><FollowUpRecallPage /></QueryClientProvider>)
}

beforeEach(() => { vi.clearAllMocks() })
afterEach(cleanup)

describe('FollowUpRecallPage', () => {
  it('lists due follow-ups and records an outcome with a note', async () => {
    svc.list.mockResolvedValue([row('1', 'Dr A', { recall_status: 'NO_ANSWER', attempts: 2, recall_note: 'try evening' })])
    svc.record.mockResolvedValue({})
    wrap()
    await screen.findByText(/UH-1/)
    expect(screen.getByText(/Last: No answer \(2 calls\) · try evening/)).toBeTruthy()
    expect(screen.getByText(/4 days ago/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Note for UH-1'), { target: { value: 'booked for Monday' } })
    fireEvent.click(screen.getByRole('button', { name: 'Booked' }))
    await waitFor(() => expect(svc.record).toHaveBeenCalledWith('1', { status: 'BOOKED', note: 'booked for Monday' }))
  })

  it('filters by doctor and can include closed ones', async () => {
    svc.list.mockResolvedValue([row('1', 'Dr A'), row('2', 'Dr B')])
    wrap()
    await screen.findByText(/UH-2/)
    fireEvent.change(screen.getByLabelText('Doctor'), { target: { value: 'Dr B' } })
    expect(screen.queryByText(/UH-1/)).toBeNull()
    fireEvent.click(screen.getByRole('checkbox'))
    await waitFor(() => expect(svc.list).toHaveBeenLastCalledWith({ include_closed: true }))
  })
})
