import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DoctorsAdminPage from './DoctorsAdminPage'
import { departmentService, doctorService } from '@/services/clinicalService'

vi.mock('@/services/clinicalService', () => ({
  departmentService: { list: vi.fn(), create: vi.fn(), update: vi.fn() },
  doctorService: { list: vi.fn(), update: vi.fn(), onboard: vi.fn() },
}))

const doctor = {
  id: 'doctor-1', user_id: 'user-1', full_name: 'Dr One', specialization: 'General Medicine',
  department_id: undefined, consultation_fee: 300, qualification: 'MBBS', experience_years: 5,
  registration_number: 'KMC-111', registration_council: 'Karnataka Medical Council',
  is_active: true, free_follow_up_days: 7, free_follow_up_visits: 1,
}

const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><DoctorsAdminPage /></MemoryRouter>
  </QueryClientProvider>,
)

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(departmentService.list).mockResolvedValue([])
  vi.mocked(doctorService.list).mockResolvedValue([doctor] as never)
  vi.mocked(doctorService.update).mockResolvedValue(doctor as never)
})
afterEach(cleanup)

describe('Doctor registration number (A-46)', () => {
  it('shows the current registration and saves an edited one', async () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'doctors' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))

    const number = screen.getByPlaceholderText('e.g. KMC-12345') as HTMLInputElement
    const council = screen.getByPlaceholderText('e.g. Karnataka Medical Council') as HTMLInputElement
    expect(number.value).toBe('KMC-111')
    expect(council.value).toBe('Karnataka Medical Council')

    fireEvent.change(number, { target: { value: 'KMC-222' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(doctorService.update).toHaveBeenCalled())
    expect(vi.mocked(doctorService.update).mock.calls[0][0]).toBe('doctor-1')
    expect(vi.mocked(doctorService.update).mock.calls[0][1]).toMatchObject({
      registration_number: 'KMC-222', registration_council: 'Karnataka Medical Council',
    })
  })
})
