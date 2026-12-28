import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import CoverList from './CoverList'
import { visitService } from '@/services/visitService'

vi.mock('@/services/visitService', () => ({ visitService: { cover: vi.fn(), handOver: vi.fn() } }))
const service = vi.mocked(visitService)
const onTaken = vi.fn()

beforeEach(() => {
  vi.clearAllMocks()
  service.cover.mockResolvedValue([{ id: 'v1', status: 'WAITING_FOR_DOCTOR', patient_name: 'Test Patient', uhid: 'U-1', doctor_name: 'Away', token_no: 7 }])
})
afterEach(cleanup)

const open = () => {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CoverList onTaken={onTaken} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: /doctor on leave/i }))
}

it('takes a patient over only once a reason is chosen', async () => {
  service.handOver.mockResolvedValue({} as never)
  open()
  fireEvent.click(await screen.findByRole('button', { name: 'Take over' }))
  const confirm = screen.getByRole('button', { name: 'Confirm take over' })
  expect(confirm).toBeDisabled()
  fireEvent.change(screen.getByLabelText(/why the doctor cannot/i), { target: { value: 'ON_LEAVE' } })
  fireEvent.click(confirm)
  await waitFor(() => expect(service.handOver).toHaveBeenCalledWith('v1', { reason: 'ON_LEAVE', note: undefined }))
  await waitFor(() => expect(onTaken).toHaveBeenCalled())
})

it('says that the list could not be loaded instead of showing it as empty', async () => {
  service.cover.mockRejectedValue(new Error('down'))
  open()
  expect(await screen.findByRole('alert')).toHaveTextContent(/could not be loaded/i)
})
