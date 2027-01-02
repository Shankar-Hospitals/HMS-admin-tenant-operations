import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { tariffService } from '@/services/tariffService'
import CardDialog from './CardDialog'

vi.mock('@/services/tariffService', () => ({ tariffService: { card: vi.fn(), saveCard: vi.fn() } }))
const tariff = vi.mocked(tariffService)
const close = vi.fn()
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

describe('What a health card gives (HMS-R053)', () => {
  afterEach(cleanup)

  it('starts empty and saves only a card that gives something', async () => {
    tariff.card.mockResolvedValue(null)
    tariff.saveCard.mockResolvedValue({} as never)
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CardDialog service={{ id: 'g', code: 'G', name: 'Gold', category: 'card', gst_rate: '0', is_active: true }} onClose={close} /></QueryClientProvider>)
    expect(await screen.findByText('This card gives nothing yet.')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()
    set('Off consultations (%)', '120')
    expect(screen.getByText('Enter 0 to 100.')).toBeInTheDocument()
    expect(save).toBeDisabled()
    set('Off consultations (%)', '20')
    set('Free consultations', '1.5')
    expect(save).toBeDisabled()
    set('Free consultations', '2')
    fireEvent.click(save)
    await waitFor(() => expect(close).toHaveBeenCalled())
    expect(tariff.saveCard).toHaveBeenCalledWith('g', { months: 12, consultation_percent: '20', lab_percent: '0', free_consultations: 2 })
  })
})
