import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import apiClient from '@/services/apiClient'
import ChangePasswordPage from './ChangePasswordPage'
import LoginPage from './LoginPage'

const login = vi.fn()
vi.mock('./useLogin', () => ({ useLogin: () => ({ mutate: login, isPending: false, error: null }) }))
vi.mock('@/services/apiClient', () => ({ default: { post: vi.fn() } }))

beforeEach(() => vi.clearAllMocks())
afterEach(cleanup)

describe('sign-in and password forms say why they did not submit', () => {
  it('login', async () => {
    render(<MemoryRouter><LoginPage /></MemoryRouter>)
    fireEvent.submit(document.querySelector('form')!)
    expect(await screen.findByText('Enter your email or username')).toBeInTheDocument()
    expect(screen.getByText('Password must be at least 6 characters')).toBeInTheDocument()
    expect(login).not.toHaveBeenCalled()
  })

  it('login sends what was typed', () => {
    render(<MemoryRouter><LoginPage /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Email or Username'), { target: { value: 'desk' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret-1' } })
    fireEvent.submit(document.querySelector('form')!)
    expect(login).toHaveBeenCalledWith({ login_id: 'desk', password: 'secret-1' })
  })

  it('change password', async () => {
    render(<MemoryRouter><ChangePasswordPage /></MemoryRouter>)
    const fill = (name: string, value: string) =>
      fireEvent.change(document.querySelector(`input[name="${name}"]`)!, { target: { value } })
    fill('current_password', 'old-secret')
    fill('new_password', 'new-secret-1')
    fill('confirm_password', 'new-secret-2')
    fireEvent.submit(document.querySelector('form')!)
    expect(await screen.findByText('Passwords do not match')).toBeInTheDocument()
    expect(apiClient.post).not.toHaveBeenCalled()
  })
})
