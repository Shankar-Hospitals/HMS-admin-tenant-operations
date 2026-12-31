import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { visitService, vitalsService } from '@/services/visitService'
import { ALL_REQUIRED } from '@/lib/vitalRequirements'
import NurseVitalsPage from './NurseVitalsPage'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/components/shared/ClinicalAlertBanner', () => ({ default: () => null }))
vi.mock('@/features/procedures/ProcedurePanels', () => ({ ProcedureNurseQueue: () => null }))
vi.mock('@/services/nurseDeptService', () => ({ nurseDeptService: { myDepartments: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/services/visitService', () => ({
  visitService: { list: vi.fn() },
  vitalsService: { get: vi.fn(), record: vi.fn(), requirementsFor: vi.fn(), skipAllowed: vi.fn().mockResolvedValue(false), skip: vi.fn() },
}))

const visit = {
  id: 'visit-1', patient_id: 'patient-1', patient_name: 'Test Patient', status: 'WAITING_FOR_NURSE',
  created_at: '2026-12-27T04:00:00Z', token_no: 1,
}
const fill = (name: string, value: string) =>
  fireEvent.change(document.querySelector(`[name="${name}"]`)!, { target: { value } })

beforeEach(async () => {
  vi.clearAllMocks()
  vi.mocked(visitService.list).mockImplementation(async params =>
    (params?.status?.includes('WAITING_FOR_NURSE') ? [visit] : []) as never)
  vi.mocked(vitalsService.get).mockRejectedValue(new Error('none'))
  vi.mocked(vitalsService.record).mockResolvedValue({} as never)
  vi.mocked(vitalsService.requirementsFor).mockResolvedValue(ALL_REQUIRED)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><NurseVitalsPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByText('Test Patient'))
})
afterEach(cleanup)

describe('Nurse vitals form', () => {
  it('shows the allowed range beside each value that stops the save', async () => {
    fill('bp_systolic', '1200')
    fill('temperature', '37')
    fill('pulse', '72.5')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))

    expect(await screen.findByText('Enter a whole number from 40 to 300')).toBeInTheDocument()
    expect(screen.getByText('Enter a number from 86 to 113.9')).toBeInTheDocument()
    expect(screen.getByText('Enter a whole number from 20 to 300')).toBeInTheDocument()
    expect(vitalsService.record).not.toHaveBeenCalled()

    fill('bp_systolic', '120')
    fill('temperature', '98.6')
    fill('pulse', '72')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(1))
    expect(vi.mocked(vitalsService.record).mock.calls[0][0]).toMatchObject({
      bp_systolic: 120, temperature: 37, pulse: 72, status: 'draft',
    })
  })

  it('does not keep saying the draft was saved when a later save is refused', async () => {
    fill('bp_systolic', '120')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(await screen.findByText('Draft saved successfully.')).toBeInTheDocument()

    fill('bp_systolic', '1200')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(await screen.findByText('Enter a whole number from 40 to 300')).toBeInTheDocument()
    expect(screen.queryByText('Draft saved successfully.')).not.toBeInTheDocument()
  })

  it('does not save a blank pain score as 0, and asks for it before sending to the doctor', async () => {
    fill('bp_systolic', '120')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(1))
    expect(vi.mocked(vitalsService.record).mock.calls[0][0].pain_score).toBeUndefined()

    fireEvent.click(screen.getByRole('button', { name: 'Complete & Send to Doctor' }))
    expect(await screen.findByText(/Cannot send to doctor.*Pain Score/)).toBeInTheDocument()
    expect(vitalsService.record).toHaveBeenCalledTimes(1)
  })

  it('still saves a pain score of 0 that the nurse entered', async () => {
    fill('pain_score', '0')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(1))
    expect(vi.mocked(vitalsService.record).mock.calls[0][0].pain_score).toBe(0)
  })
})

describe('Nurse vitals form when moving between patients', () => {
  const value = (name: string) => document.querySelector<HTMLInputElement>(`[name="${name}"]`)?.value

  it('asks for the visits in two requests, by their current names (HMS-R005, HMS-R031)', async () => {
    const asked = vi.mocked(visitService.list).mock.calls.map(([params]) => params?.status)
    expect(asked.sort()).toEqual(['CONSULTATION_COMPLETED,CLOSED', 'WAITING_FOR_NURSE,IN_PRE_VITAL'])
  })

  it('has no dispatch list, and shows who was completed today (HMS-R031)', async () => {
    cleanup()
    const done = { ...visit, id: 'visit-9', patient_name: 'Seen Patient', status: 'CLOSED', created_at: new Date().toISOString() }
    vi.mocked(visitService.list).mockImplementation(async params => (params?.status?.includes('CLOSED') ? [done] : []) as never)
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><NurseVitalsPage /></MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: /Completed Today\s*1/ }))
    expect(screen.getByText('Seen Patient')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.queryByText(/dispatch/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /close visit/i })).not.toBeInTheDocument()
  })

  it('starts the next patient empty and reloads the first patient\'s own draft', async () => {
    cleanup()
    const second = { ...visit, id: 'visit-2', patient_id: 'patient-2', patient_name: 'Second Patient' }
    vi.mocked(visitService.list).mockImplementation(async params =>
      (params?.status?.includes('WAITING_FOR_NURSE') ? [visit, second] : []) as never)
    vi.mocked(vitalsService.get).mockImplementation(async id => {
      if (id === 'visit-1') return { status: 'draft', pulse: 111, allergies: 'Penicillin', general_condition: 'stable' } as never
      throw new Error('none')
    })
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><NurseVitalsPage /></MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByText('Test Patient'))
    await waitFor(() => expect(value('pulse')).toBe('111'))
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(await screen.findByText('Draft saved successfully.')).toBeInTheDocument()

    fireEvent.click(screen.getByText('Second Patient'))
    await waitFor(() => expect(vitalsService.get).toHaveBeenCalledWith('visit-2'))
    expect(value('pulse')).toBe('')
    expect(value('allergies')).toBe('')
    expect(screen.queryByText('Draft saved successfully.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(2))
    expect(vi.mocked(vitalsService.record).mock.calls[1][0]).toMatchObject({ visit_id: 'visit-2', pulse: undefined, allergies: undefined })

    fireEvent.click(screen.getByText('Test Patient'))
    await waitFor(() => expect(value('pulse')).toBe('111'))
    expect(value('allergies')).toBe('Penicillin')
  })
})

describe('Nurse vitals form by department (HMS-R037)', () => {
  const send = () => fireEvent.click(screen.getByRole('button', { name: 'Complete & Send to Doctor' }))
  const reopen = async (levels: Partial<typeof ALL_REQUIRED>) => {
    vi.mocked(vitalsService.requirementsFor).mockResolvedValue({ ...ALL_REQUIRED, ...levels })
    cleanup()
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><NurseVitalsPage /></MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByText('Test Patient'))
  }

  it('shows and requires only what the department asks for', async () => {
    const hidden = Object.fromEntries(Object.keys(ALL_REQUIRED).map(vital => [vital, 'hidden'])) as typeof ALL_REQUIRED
    await reopen({ ...hidden, pulse: 'required', weight: 'optional' })
    await waitFor(() => expect(screen.queryByLabelText(/Systolic/)).not.toBeInTheDocument())
    expect(screen.queryByText(/BMI/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Weight (kg)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: /known no allergies/i }))
    send()
    expect(await screen.findByText(/^Cannot send to doctor\. Complete: Pulse\. If one could not/)).toBeInTheDocument()
    fill('pulse', '80')
    send()
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(1))
    expect(vi.mocked(vitalsService.record).mock.calls[0][0]).toMatchObject({ pulse: 80, status: 'completed', known_no_allergies: true })
  })

  it('takes a reason instead of a measurement, and forgets it for the next patient', async () => {
    const optional = Object.fromEntries(Object.keys(ALL_REQUIRED).map(vital => [vital, 'optional'])) as typeof ALL_REQUIRED
    await reopen({ ...optional, weight: 'required', pulse: 'required' })
    const why = await screen.findByLabelText('Weight not taken, reason')
    await waitFor(() => expect(screen.queryByLabelText('Height not taken, reason')).not.toBeInTheDocument())
    fireEvent.change(why, { target: { value: 'Patient refused' } })
    fireEvent.change(screen.getByLabelText('Pulse not taken, reason'), { target: { value: 'other' } })
    fireEvent.click(screen.getByRole('checkbox', { name: /known no allergies/i }))
    send()
    expect(await screen.findByText(/Complete: Pulse\./)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Pulse not taken, other reason'), { target: { value: 'Plaster on arm' } })
    send()
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(1))
    expect(vi.mocked(vitalsService.record).mock.calls[0][0].not_taken).toEqual({ weight: 'Patient refused', pulse: 'Plaster on arm' })
    fireEvent.click(await screen.findByText('Test Patient'))
    expect(await screen.findByLabelText('Weight not taken, reason')).toHaveValue('')
  })
})

describe('Sending a patient on without vitals (HMS-R045)', () => {
  it('is offered to a senior nurse, and the vitals can still be completed afterwards', async () => {
    expect(screen.queryByRole('button', { name: /Care cannot wait/ })).not.toBeInTheDocument()
    cleanup()
    let current: object = visit
    vi.mocked(vitalsService.skipAllowed).mockResolvedValue(true)
    vi.mocked(vitalsService.skip).mockImplementation(async () => {
      current = { ...visit, status: 'WAITING_FOR_DOCTOR', vitals_skip: { at: '2026-12-31T04:30:00Z', by_name: 'Nurse One', reason: 'URGENT', taken_later: false } }
    })
    vi.mocked(visitService.list).mockImplementation(async params => (params?.vitals_owed ? [current] : []) as never)
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><NurseVitalsPage /></MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByText('Test Patient'))
    fill('pulse', '104')
    fireEvent.click(await screen.findByRole('button', { name: /Care cannot wait/ }))
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'URGENT' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send without vitals' }))
    expect(await screen.findByText('Sent without vitals')).toBeInTheDocument()
    expect(vi.mocked(vitalsService.skip).mock.calls[0][0]).toEqual({ visitId: 'visit-1', reason: 'URGENT', note: undefined })
    expect(document.querySelector<HTMLInputElement>('[name="pulse"]')).toHaveValue(104)     // what was typed is still there
    expect(screen.queryByRole('button', { name: /Care cannot wait/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Vitals' }))
    expect(await screen.findByText(/^Not complete yet\. Complete:/)).toBeInTheDocument()
  })
})
