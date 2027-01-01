import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { userService } from '@/services/clinicalService'
import UsersAdminPage from './UsersAdminPage'

vi.mock('@/services/clinicalService', () => ({
  userService: { list: vi.fn().mockResolvedValue([]), create: vi.fn(), update: vi.fn(), resetPassword: vi.fn() },
  departmentService: { list: vi.fn().mockResolvedValue([]) },
}))
vi.mock('@/services/nurseDeptService', () => ({ nurseDeptService: {} }))

afterEach(cleanup)

describe('Add Staff form', () => {
  it('names each field that stops the account being created', async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><UsersAdminPage /></MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: '+ Add Staff' }))
    fireEvent.click(screen.getByRole('button', { name: 'Create Staff' }))

    expect(await screen.findByText('Name required')).toBeInTheDocument()
    expect(screen.getByText('Role required')).toBeInTheDocument()
    expect(screen.getByText('Gender required')).toBeInTheDocument()
    expect(screen.getByText('Enter exactly 10 digits')).toBeInTheDocument()
    expect(userService.create).not.toHaveBeenCalled()
  })
})

const nurse = { id: 'u1', full_name: 'Asha Rao', username: 'asha', email: null, phone: '+919000000001', role: 'nurse', is_active: true, tenant_name: 't' }
async function openReset(user: object = nurse) {
  vi.mocked(userService.list).mockResolvedValue([user] as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><UsersAdminPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByTitle('Reset Password'))
}
const answer = (delivery_status: string) => ({ username: 'asha', phone: nurse.phone, temporary_password: 'Once-Only-1', delivery_status }) as never

describe('Reset password (HMS-R023)', () => {
  it.each([
    ['not_configured', /no SMS or WhatsApp service is set up/],
    ['failed', /could not be sent/],
  ])('says that nothing was sent (%s) and shows the password to hand over', async (status, words) => {
    vi.mocked(userService.resetPassword).mockResolvedValue(answer(status))
    await openReset()
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(words)
    expect(screen.getByText('Once-Only-1')).toBeInTheDocument()
    expect(screen.queryByText(/handed to the message service/)).toBeNull()
    expect(userService.resetPassword).toHaveBeenLastCalledWith('u1', 'sms')
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByText('Once-Only-1')).toBeNull()
  })

  it('says when the message service took it, and keeps the password as a fallback', async () => {
    vi.mocked(userService.resetPassword).mockResolvedValue(answer('sent'))
    await openReset()
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByText(/handed to the message service/)).toBeInTheDocument()
    expect(screen.getByText('Once-Only-1')).toBeInTheDocument()
  })

  it('only shows the password when the person has no phone number', async () => {
    vi.mocked(userService.resetPassword).mockResolvedValue(answer('not_requested'))
    await openReset({ ...nurse, phone: null })
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/as you chose/)
    expect(userService.resetPassword).toHaveBeenLastCalledWith('u1', 'none')
  })
})

describe('Further roles (HMS-R069)', () => {
  it('shows, adds and takes away roles next to the main one', async () => {
    vi.mocked(userService.update).mockResolvedValue({} as never)
    vi.mocked(userService.list).mockResolvedValue([{ ...nurse, role: 'receptionist', extra_roles: ['nurse'] }] as never)
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><UsersAdminPage /></MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Receptionist, Nurse')).toBeInTheDocument()
    fireEvent.click(screen.getByTitle('Edit'))
    const further = within(screen.getByRole('group', { name: 'Further roles (optional)' }))
    expect(further.queryByLabelText('Receptionist')).toBeNull()        // the main role is not offered again
    expect(further.queryByLabelText('Doctor')).toBeNull()
    expect(further.getByLabelText('Nurse')).toBeChecked()
    fireEvent.click(further.getByLabelText('Nurse'))
    fireEvent.click(further.getByLabelText('Billing Officer'))
    fireEvent.click(screen.getByRole('button', { name: /^Save/ }))
    await waitFor(() => expect(userService.update).toHaveBeenCalledWith('u1', { full_name: 'Asha Rao', extra_roles: ['billing_officer'] }))
  })
})

it('offers the auditor role on its own, never next to another (HMS-R046)', async () => {
  vi.mocked(userService.list).mockResolvedValue([])
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><UsersAdminPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: '+ Add Staff' }))
  expect(screen.getByRole('group', { name: /Further roles/ })).not.toHaveTextContent('Auditor')
  fireEvent.change(screen.getByRole('combobox', { name: 'Role' }), { target: { value: 'auditor' } })
  await waitFor(() => expect(screen.queryByRole('group', { name: /Further roles/ })).toBeNull())
})
