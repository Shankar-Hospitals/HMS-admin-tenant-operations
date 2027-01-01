import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { auditLogService, type AuditEntry } from '@/services/auditLogService'
import AuditLogPage from './AuditLogPage'

vi.mock('@/services/auditLogService', () => ({ auditLogService: { options: vi.fn(), search: vi.fn() } }))
const service = vi.mocked(auditLogService)

const entry = (over: Partial<AuditEntry> = {}): AuditEntry => ({
  id: 'a1', at: '2026-12-10T06:30:00Z', user_id: 'u1', user_name: 'Test Biller', role: 'billing_officer', action: 'UPDATE',
  resource_type: 'cashier_shift', resource_id: 'r1', patient_uhid: 'T-1', visit_id: null, reason: 'Counted again', contents_hidden: false,
  changes: [{ field: 'closing_cash', before: '100.00', after: '90.00' }], source_ip: '10.0.0.9', request_id: 'q', ...over,
})
const open = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AuditLogPage /></QueryClientProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  service.options.mockResolvedValue({ people: [{ id: 'u1', name: 'Test Biller', role: 'billing_officer' }], actions: ['UPDATE'], resource_types: ['cashier_shift'] })
  service.search.mockResolvedValue([entry()])
})
afterEach(cleanup)

describe('Audit log (HMS-R046)', () => {
  it('says who changed what, from what to what', async () => {
    open()
    const row = (await screen.findByText('Test Biller')).closest('tr')!
    for (const text of ['Billing Officer', 'Update', 'Cashier shift', 'T-1', 'Counted again', /10\.0\.0\.9/]) expect(within(row).getByText(text)).toBeInTheDocument()
    expect(row).toHaveTextContent('Closing cash: 100.00 changed to 90.00')
  })

  it('searches only when asked, because each search is recorded', async () => {
    open()
    await screen.findByText('Test Biller')
    expect(service.search).toHaveBeenCalledTimes(1)
    fireEvent.change(screen.getByLabelText('Patient UHID'), { target: { value: ' T-9 ' } })
    fireEvent.change(screen.getByLabelText('Done by'), { target: { value: 'u1' } })
    expect(service.search).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(service.search).toHaveBeenCalledTimes(2))
    const asked = service.search.mock.lastCall![0]
    expect(asked).toMatchObject({ uhid: 'T-9', user_id: 'u1', page: 1 })
    expect(asked).not.toHaveProperty('action')
  })

  it('tells an auditor which fields changed and that the contents are hidden', async () => {
    service.search.mockResolvedValue([entry({ resource_type: 'consultation', contents_hidden: true, reason: null, changes: [{ field: 'notes' }] })])
    open()
    expect(await screen.findByText(/Notes\. Contents are not shown to an auditor/)).toBeInTheDocument()
  })

  it('passes on what is wrong with the search', async () => {
    service.search.mockRejectedValue({ response: { status: 404, data: { detail: 'No patient has this UHID.' } } })
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('No patient has this UHID.')
  })

  it('names what HMS did by itself, and folds long lists of fields', async () => {
    service.search.mockResolvedValue([entry({ user_id: null, user_name: null, role: null, changes: ['a', 'b', 'c', 'd', 'e'].map(field => ({ field, after: true })) })])
    open()
    expect(await screen.findByText('HMS itself')).toBeInTheDocument()
    expect(screen.getByText('5 fields')).toBeInTheDocument()
  })
})
