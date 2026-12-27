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

describe('Department and doctor forms say why they did not save', () => {
  const openDoctors = () => fireEvent.click(screen.getByRole('button', { name: 'doctors' }))

  it('new department without a name, then a server refusal', async () => {
    vi.mocked(departmentService.create).mockRejectedValue({ response: { data: { detail: 'Department already exists' } } })
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: '+ New Department' }))
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByText('Name required')).toBeInTheDocument()

    fireEvent.change(screen.getByPlaceholderText('e.g. Cardiology'), { target: { value: 'Cardiology' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByText('Department already exists')).toBeInTheDocument()
  })

  it('new doctor names each missing field instead of leaving the button dead', async () => {
    renderPage()
    openDoctors()
    fireEvent.click(await screen.findByRole('button', { name: '+ Add Doctor' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Doctor' }))
    expect(await screen.findByText('Valid email required')).toBeInTheDocument()
    expect(screen.getByText('Enter exactly 10 digits')).toBeInTheDocument()
    expect(screen.getByText('Name required')).toBeInTheDocument()
    expect(screen.getByText('Specialization required')).toBeInTheDocument()
    expect(doctorService.onboard).not.toHaveBeenCalled()
  })

  it('keeps the cursor in the field when a message appears while typing', async () => {
    renderPage()
    openDoctors()
    fireEvent.click(await screen.findByRole('button', { name: '+ Add Doctor' }))
    const name = document.querySelector<HTMLInputElement>('input[name="full_name"]')!
    name.focus()
    fireEvent.change(name, { target: { value: 'A' } })
    fireEvent.change(name, { target: { value: '' } })
    expect(await screen.findByText('Name required')).toBeInTheDocument()
    expect(document.activeElement).toBe(document.querySelector('input[name="full_name"]'))
  })

  it('edit doctor shows an out-of-range value and a server refusal', async () => {
    vi.mocked(doctorService.update).mockRejectedValue({ response: { data: { detail: 'Registration number already used' } } })
    renderPage()
    openDoctors()
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    const years = document.querySelector<HTMLInputElement>('input[name="experience_years"]')!
    fireEvent.change(years, { target: { value: '75' } })
    fireEvent.submit(years.closest('form')!)
    expect(await screen.findByText('Enter a number from 0 to 60')).toBeInTheDocument()
    expect(doctorService.update).not.toHaveBeenCalled()

    fireEvent.change(document.querySelector('input[name="experience_years"]')!, { target: { value: '7' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Registration number already used')).toBeInTheDocument()
  })
})
