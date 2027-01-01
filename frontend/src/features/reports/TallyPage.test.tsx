import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { tallyService } from '@/services/tallyService'
import TallyPage from './TallyPage'

vi.mock('@/services/tallyService', () => ({ tallyService: { overview: vi.fn(), names: vi.fn(), saveNames: vi.fn(), file: vi.fn() } }))
const tally = vi.mocked(tallyService)
const names = { ledgers: { patients: 'OPD Patients', money_cash: 'Cash' }, voucher_types: { billed: 'Journal' } }

describe('File for Tally (HMS-R053)', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    tally.overview.mockResolvedValue({ last_day: '2026-12-28', last_made_at: '2026-12-29T05:00:00Z', yesterday: '2026-12-31', changed: ['2026-12-27'] })
    tally.names.mockResolvedValue(names)
    render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><TallyPage /></QueryClientProvider></MemoryRouter>)
  })

  it('starts on the day after the last one, says what changed, and makes the file', async () => {
    tally.file.mockResolvedValue(new Blob(['<ENVELOPE/>']))
    expect(await screen.findByText(/Changed since they were in a file: 27\/12\/2026/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Download the file' }))
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled())
    expect(tally.file).toHaveBeenCalledWith('2026-12-29', '2026-12-31')
  })

  it('shows why a file was refused, although the answer is a file too', async () => {
    tally.file.mockRejectedValue({ response: { status: 409, data: new Blob([JSON.stringify({ detail: 'A day can be handed over once it is over' })]) } })
    fireEvent.click(await screen.findByRole('button', { name: 'Download the file' }))
    expect(await screen.findByText('A day can be handed over once it is over')).toBeTruthy()
  })

  it('saves the names, and none can be empty', async () => {
    tally.saveNames.mockImplementation(n => Promise.resolve(n))
    const owed = await screen.findByLabelText('What patients owe')
    const save = screen.getByRole('button', { name: 'Save the names' }) as HTMLButtonElement
    fireEvent.change(owed, { target: { value: ' ' } })
    expect(save.disabled).toBe(true)
    fireEvent.change(owed, { target: { value: 'Sundry Debtors OPD' } })
    fireEvent.click(save)
    expect(await screen.findByText('Saved.')).toBeTruthy()
    expect(tally.saveNames.mock.calls[0][0]).toEqual({ ...names, ledgers: { ...names.ledgers, patients: 'Sundry Debtors OPD' } })
  })
})
