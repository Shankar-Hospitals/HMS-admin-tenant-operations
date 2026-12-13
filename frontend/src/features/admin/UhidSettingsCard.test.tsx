import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UhidSettingsCard from './UhidSettingsCard'
import { uhidSettingsService } from '@/services/uhidSettingsService'

vi.mock('@/services/uhidSettingsService', () => ({ uhidSettingsService: { get: vi.fn(), put: vi.fn() } }))
const service = vi.mocked(uhidSettingsService)
afterEach(cleanup)

describe('UhidSettingsCard (A-21)', () => {
  it('previews the next UHID and saves the format with a continued series', async () => {
    service.get.mockResolvedValue({ prefix: 'UHID', separator: '-', digits: 5, next_number: 1, next_uhid: 'UHID-00001' })
    service.put.mockResolvedValue({ prefix: 'SSSH', separator: '-', digits: 5, next_number: 4500, next_uhid: 'SSSH-04500' })
    render(<QueryClientProvider client={new QueryClient()}><UhidSettingsCard /></QueryClientProvider>)
    const prefix = await screen.findByLabelText('UHID prefix')
    expect(screen.getByText('UHID-00001')).toBeInTheDocument()
    fireEvent.change(prefix, { target: { value: 'SSSH' } })
    fireEvent.change(screen.getByLabelText('Next UHID number'), { target: { value: '4500' } })
    expect(screen.getByText('SSSH-04500')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.put).toHaveBeenCalledWith({ prefix: 'SSSH', separator: '-', digits: 5, next_number: 4500 }))
  })
})
