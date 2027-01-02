import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { pharmacyRetailService } from '@/services/pharmacyRetailService'
import RetailCounterSettings from './RetailCounterSettings'

vi.mock('@/services/pharmacyRetailService', () => ({ pharmacyRetailService: { limits: vi.fn(), saveLimits: vi.fn(), sellers: vi.fn(), allow: vi.fn(), locations: vi.fn() } }))
const retail = vi.mocked(pharmacyRetailService)
const limits = { non_controlled_validity_days: 30, non_controlled_max_supply_days: 30, controlled_validity_days: 7, controlled_max_supply_days: 7 }

describe('Settings of the retail counter (HMS-R056)', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    retail.limits.mockResolvedValue(limits)
    retail.locations.mockResolvedValue([{ id: 'p1', location_name: 'Main' }] as never)
    retail.sellers.mockResolvedValue([{ user_id: 'u1', full_name: 'Asha', pharmacy_location_ids: [] }, { user_id: 'u2', full_name: 'Ravi', pharmacy_location_ids: ['p1'] }])
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RetailCounterSettings /></QueryClientProvider>)
  })

  it('lets a pharmacist sell at a counter and takes it back', async () => {
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Asha may sell at Main' }))
    await waitFor(() => expect(retail.allow).toHaveBeenCalledWith('u1', 'p1', true))
    const ravi = screen.getByRole('checkbox', { name: 'Ravi may sell at Main' }) as HTMLInputElement
    await waitFor(() => expect(ravi.disabled).toBe(false))
    fireEvent.click(ravi)
    await waitFor(() => expect(retail.allow).toHaveBeenCalledWith('u2', 'p1', false))
  })

  it('saves the limits within what is allowed', async () => {
    retail.saveLimits.mockImplementation(l => Promise.resolve(l))
    const field = await screen.findByLabelText('Controlled medicines: supply for at most (days)')
    const save = screen.getByRole('button', { name: 'Save the limits' }) as HTMLButtonElement
    fireEvent.change(field, { target: { value: '8' } })
    expect(screen.getByText('Enter 1 to 7.')).toBeTruthy()
    expect(save.disabled).toBe(true)
    fireEvent.change(field, { target: { value: '5' } })
    fireEvent.click(save)
    expect(await screen.findByText('Saved.')).toBeTruthy()
    expect(retail.saveLimits).toHaveBeenCalledWith({ ...limits, controlled_max_supply_days: 5 })
  })
})
