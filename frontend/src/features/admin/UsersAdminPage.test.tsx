import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { userService } from '@/services/clinicalService'
import UsersAdminPage from './UsersAdminPage'

vi.mock('@/services/clinicalService', () => ({
  userService: { list: vi.fn().mockResolvedValue([]), create: vi.fn(), update: vi.fn() },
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
