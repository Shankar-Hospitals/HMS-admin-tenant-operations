import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { routingService, type PatientRouteStep } from '@/services/routingService'
import PatientRoutingPage from './PatientRoutingPage'

vi.mock('@/services/routingService', () => ({ routingService: { listSteps: vi.fn(), getForVisit: vi.fn(), listPrescriptionDocuments: vi.fn() } }))
vi.mock('@/hooks/useViewOnly', () => ({ useViewOnly: () => false }))

const step = (destination: PatientRouteStep['destination']): PatientRouteStep => ({
  id: destination, route_id: 'r', visit_id: 'v', destination, status: 'IN_SERVICE', late_presentation: false,
})

describe('PatientRoutingPage (HMS-R007)', () => {
  beforeEach(() => {
    vi.mocked(routingService.listSteps).mockResolvedValue([step('PHARMACY'), step('LAB'), step('BILLING')])
  })

  it('says when a department step completes instead of offering a button the server refuses', async () => {
    render(<QueryClientProvider client={new QueryClient()}><PatientRoutingPage /></QueryClientProvider>)
    expect(await screen.findByText('Completes when the medicine is dispensed')).toBeInTheDocument()
    expect(screen.getByText('Completes when the results are verified')).toBeInTheDocument()
    expect(screen.getByText('Completes when the bill is paid')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Complete service' })).not.toBeInTheDocument()
  })
})
