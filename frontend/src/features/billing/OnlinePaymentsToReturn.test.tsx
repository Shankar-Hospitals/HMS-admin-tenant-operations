/** HMS-R047: billing returns money paid while booking, after it was asked once more; others do not see it. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import OnlinePaymentsToReturn from './OnlinePaymentsToReturn'

const api = vi.hoisted(() => ({ onlinePaymentsToReturn: vi.fn(), returnOnlinePayment: vi.fn(), onlinePaymentReturnedByHand: vi.fn() }))
const role = vi.hoisted(() => ({ value: 'billing_officer' }))
vi.mock('@/services/clinicalService', () => ({ billingService: api }))
vi.mock('@/lib/roles', () => ({ useHasRole: (...roles: string[]) => roles.includes(role.value) }))

const ROW = { id: 'p1', patient_id: 'x', patient_name: 'Test Payer', uhid: 'T-1', doctor_name: 'Dr Test', slot_time: '2030-01-02T05:00:00Z',
  paid_at: '2030-01-01T05:00:00Z', paid: '500.00', to_return: '500.00', no_show: false, reason: 'the appointment was cancelled', failure: null }
afterEach(cleanup)
beforeEach(() => {
  role.value = 'billing_officer'
  Object.values(api).forEach(f => f.mockReset().mockResolvedValue(undefined))
  api.onlinePaymentsToReturn.mockResolvedValue([ROW, { ...ROW, id: 'p2', no_show: true, reason: null, failure: 'Razorpay: no' }])
})
const show = () => render(<QueryClientProvider client={new QueryClient()}><OnlinePaymentsToReturn /></QueryClientProvider>)

test('returned online after a question, or another way with a note', async () => {
  show()
  expect(await screen.findByText(/to return: the appointment was cancelled/i)).toBeInTheDocument()
  expect(screen.getByText(/the patient did not come/i)).toBeInTheDocument()
  expect(screen.getByText(/not returned. razorpay: no/i)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Return online' }))
  expect(api.returnOnlinePayment).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Return money' }))
  await waitFor(() => expect(api.returnOnlinePayment).toHaveBeenCalledWith('p1'))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Return money' })).toBeNull())
  fireEvent.click(screen.getAllByRole('button', { name: 'Returned another way' })[1])
  fireEvent.change(screen.getByLabelText('How was it returned?'), { target: { value: 'Bank transfer' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(api.onlinePaymentReturnedByHand).toHaveBeenCalledWith('p2', 'Bank transfer'))
})

test('the desk does not see it', () => {
  role.value = 'receptionist'
  show()
  expect(screen.queryByRole('region')).toBeNull()
  expect(api.onlinePaymentsToReturn).not.toHaveBeenCalled()
})
