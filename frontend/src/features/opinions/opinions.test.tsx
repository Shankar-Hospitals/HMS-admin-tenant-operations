import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import OpinionAlerts from './OpinionAlerts'
import OpinionDesk from './OpinionDesk'
import OpinionPanel from './OpinionPanel'
import OpinionRequestsPage from './OpinionRequestsPage'
import OpinionFeesCard from '@/features/admin/OpinionFeesCard'
import { opinionService, type Opinion, type OpinionCase, type OpinionDeskItem } from '@/services/opinionService'
import { departmentService, doctorService } from '@/services/clinicalService'
import { useAuthStore } from '@/features/auth/authStore'

import { useWebSocket } from '@/hooks/useWebSocket'
vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/clinicalService', () => ({ doctorService: { list: vi.fn() }, departmentService: { list: vi.fn() } }))
vi.mock('@/services/opinionService', () => ({
  opinionService: Object.fromEntries(['request', 'attach', 'forVisit', 'mine', 'cancel', 'markRead', 'incoming', 'case',
    'saveDraft', 'sign', 'decline', 'openFile', 'openLabReport', 'reception', 'bill', 'patientDeclines', 'fees', 'setFees']
    .map(name => [name, vi.fn()])),
}))
const svc = vi.mocked(opinionService)

const opinion: Opinion = {
  id: 'o1', visit_id: 'v1', patient_id: 'p1', status: 'REQUESTED', urgency: 'routine', question: 'Is this ischaemic?', to_doctor_id: 'd2',
  created_at: '2026-12-28T08:00:00Z', fee: '0.00', billing_status: 'NONE', patient_name: 'Test Patient', uhid: 'UH-1',
  from_doctor_name: 'Gp', to_doctor_name: 'Heart', to_department_name: 'Cardiology', files: [],
}
const visitCase = (o: Partial<Opinion> = {}): OpinionCase => ({
  opinion: { ...opinion, ...o }, patient: { name: 'Test Patient', uhid: 'UH-1', gender: 'female', age: 56 },
  clinical: { chief_complaint: 'Chest pain', allergies: [{ allergen: 'Penicillin' }], vitals: { bp_systolic: 150, bp_diastolic: 90 } },
  notes: 'On exertion', medicines: [],
  lab_orders: [{ id: 'l1', status: 'verified', tests: [{ test_name: 'Troponin' }], results: { TROP: '0.4' }, critical_flags: { TROP: true }, has_report: false }],
})

function wrap(ui: React.ReactElement) {
  const router = createMemoryRouter([{ path: '/', element: ui }, { path: '*', element: <p>Other page</p> }])
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RouterProvider router={router} /></QueryClientProvider>)
  return router
}

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ accessToken: 't', user: { role: 'doctor' } } as never)
  vi.mocked(doctorService.list).mockResolvedValue([
    { id: 'd1', full_name: 'Gp', specialization: 'GM', is_active: true }, { id: 'd2', full_name: 'Heart', specialization: 'Cardiology', is_active: true }] as never)
  vi.mocked(departmentService.list).mockResolvedValue([{ id: 'dep1', name: 'Cardiology' }] as never)
})
afterEach(cleanup)

describe('OpinionPanel (the visit doctor)', () => {
  const panel = (saveNotes = vi.fn().mockResolvedValue(true), canAsk = true) => {
    wrap(<OpinionPanel visitId="v1" doctorId="d1" canAsk={canAsk} saveNotes={saveNotes} />)
    return saveNotes
  }
  const fillIn = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Ask for an opinion' }))
    await screen.findByRole('option', { name: /Dr. Heart/ })
    expect(screen.queryByRole('option', { name: /Dr. Gp/ })).toBeNull()
    fireEvent.change(screen.getByLabelText('Ask whom'), { target: { value: 'doctor:d2' } })
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'Is this ischaemic?' } })
  }

  it('saves the notes, sends the request, then attaches the files', async () => {
    svc.forVisit.mockResolvedValue([])
    svc.request.mockResolvedValue(opinion)
    const saveNotes = panel()
    await fillIn()
    const file = new File(['x'], 'ecg.png', { type: 'image/png' })
    fireEvent.change(screen.getByLabelText('Attach files'), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: 'Send request' }))
    await waitFor(() => expect(svc.attach).toHaveBeenCalledWith('o1', 'ecg.png', file))
    expect(saveNotes).toHaveBeenCalled()
    expect(svc.request).toHaveBeenCalledWith({ visit_id: 'v1', to_doctor_id: 'd2', question: 'Is this ischaemic?', urgency: 'routine' })
  })

  it('does not send when the notes cannot be saved', async () => {
    svc.forVisit.mockResolvedValue([])
    panel(vi.fn().mockResolvedValue(false))
    await fillIn()
    fireEvent.click(screen.getByRole('button', { name: 'Send request' }))
    expect(await screen.findByText(/notes could not be saved/)).toBeTruthy()
    expect(svc.request).not.toHaveBeenCalled()
  })

  it('says which file was not attached', async () => {
    svc.forVisit.mockResolvedValue([])
    svc.request.mockResolvedValue(opinion)
    svc.attach.mockRejectedValue({ response: { data: { detail: 'The file is larger than 10 MB' } } })
    panel()
    await fillIn()
    fireEvent.change(screen.getByLabelText('Attach files'), { target: { files: [new File(['x'], 'xray.png')] } })
    fireEvent.click(screen.getByRole('button', { name: 'Send request' }))
    expect(await screen.findByText(/xray.png: The file is larger than 10 MB/)).toBeTruthy()
  })

  it('shows the signed opinion and marks it as read', async () => {
    svc.forVisit.mockResolvedValue([{ ...opinion, status: 'ANSWERED', findings: 'No acute changes', suggested_medicines: 'Aspirin', signed_name: 'Heart' }])
    svc.markRead.mockResolvedValue(opinion)
    panel()
    expect(await screen.findByText(/No acute changes/)).toBeTruthy()
    expect(screen.getByText(/not prescribed yet/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Mark as read' }))
    await waitFor(() => expect(svc.markRead).toHaveBeenCalledWith('o1'))
  })

  it('is hidden on a closed visit that had no opinion', async () => {
    svc.forVisit.mockResolvedValue([])
    panel(undefined, false)
    await waitFor(() => expect(svc.forVisit).toHaveBeenCalled())
    expect(screen.queryByText('Specialist opinion')).toBeNull()
  })
})

describe('OpinionAlerts', () => {
  it('tells the doctor what is asked of them and what came back', async () => {
    svc.incoming.mockResolvedValue([{ ...opinion, urgency: 'urgent' }])
    svc.mine.mockResolvedValue([{ ...opinion, id: 'o2', visit_id: 'v2', status: 'ANSWERED' }, { ...opinion, id: 'o3' }])
    const onOpenVisit = vi.fn()
    wrap(<OpinionAlerts onOpenVisit={onOpenVisit} />)
    expect((await screen.findByRole('status')).textContent).toMatch(/1 opinion is asked of you, 1 urgent/)
    fireEvent.click(await screen.findByRole('button', { name: /New opinion/ }))
    expect(onOpenVisit).toHaveBeenCalledWith('v2')
    expect(screen.getAllByRole('button')).toHaveLength(1)   // one that is only waiting is not an alert
  })

  it('refreshes for an opinion, not for every patient in the hospital (HMS-R005)', async () => {
    svc.incoming.mockResolvedValue([])
    svc.mine.mockResolvedValue([])
    wrap(<OpinionAlerts onOpenVisit={vi.fn()} />)
    await waitFor(() => expect(svc.incoming).toHaveBeenCalledTimes(1))
    const onUpdate = vi.mocked(useWebSocket).mock.lastCall![1]
    vi.useFakeTimers()
    try {
      onUpdate({ event: 'visit_status_changed', visit_id: 'v1' })
      await vi.advanceTimersByTimeAsync(3_000)
      expect(svc.incoming).toHaveBeenCalledTimes(1)
      onUpdate({ event: 'opinion_answered', visit_id: 'v1', opinion_id: 'o1' })
      await vi.advanceTimersByTimeAsync(3_000)
      expect(svc.incoming).toHaveBeenCalledTimes(2)
    } finally { vi.useRealTimers() }
  })

  it('asks nothing for a hospital admin', () => {
    useAuthStore.setState({ user: { role: 'hospital_admin' } } as never)
    wrap(<OpinionAlerts onOpenVisit={vi.fn()} />)
    expect(svc.incoming).not.toHaveBeenCalled()
  })
})

describe('OpinionRequestsPage (the specialist)', () => {
  const openCase = async (o: Partial<Opinion> = {}) => {
    svc.incoming.mockResolvedValue([{ ...opinion, ...o }, { ...opinion, id: 'o2', patient_name: 'Second Patient' }])
    svc.case.mockResolvedValue(visitCase(o))
    const router = wrap(<OpinionRequestsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Test Patient/ }))
    await screen.findByText('Your opinion')
    return router
  }

  it('shows the visit and signs only after a confirmation', async () => {
    svc.sign.mockResolvedValue(opinion)
    await openCase()
    expect(screen.getByText(/Allergies: Penicillin/)).toBeTruthy()
    expect(screen.getByText(/TROP: 0.4 \(critical\)/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText(/Findings/), { target: { value: 'No acute changes' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign opinion' }))
    expect(svc.sign).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Sign and send' }))
    expect(await screen.findByText('Your opinion was sent to Dr. Gp.')).toBeTruthy()
    expect(svc.sign).toHaveBeenCalledWith('o1', { findings: 'No acute changes', advice: '', suggested_medicines: '', visit_needed: null })
  })

  it('can ask to see the patient without writing findings', async () => {
    svc.sign.mockResolvedValue(opinion)
    await openCase()
    const sign = screen.getByRole('button', { name: 'Sign opinion' }) as HTMLButtonElement
    expect(sign.disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('I need to see this patient'))
    fireEvent.change(screen.getByLabelText('How soon'), { target: { value: 'urgent' } })
    expect(screen.getByText(/Dr. Gp closes this case first/)).toBeTruthy()
    fireEvent.click(sign)
    fireEvent.click(screen.getByRole('button', { name: 'Sign and send' }))
    await waitFor(() => expect(svc.sign).toHaveBeenCalledWith('o1', { findings: '', advice: '', suggested_medicines: '', visit_needed: 'urgent' }))
  })

  it('saves the typed text before another request or page opens, and stays when that fails', async () => {
    const router = await openCase()
    fireEvent.change(screen.getByLabelText(/Findings/), { target: { value: 'half done' } })
    svc.saveDraft.mockRejectedValueOnce(new Error('offline'))
    fireEvent.click(screen.getByRole('button', { name: /Second Patient/ }))
    expect(await screen.findByText(/Your text is still here/)).toBeTruthy()
    expect((screen.getByLabelText(/Findings/) as HTMLTextAreaElement).value).toBe('half done')
    expect(svc.case).not.toHaveBeenCalledWith('o2')
    svc.saveDraft.mockResolvedValue(opinion)
    await router.navigate('/elsewhere')
    expect(await screen.findByText('Other page')).toBeTruthy()
    expect(svc.saveDraft).toHaveBeenLastCalledWith('o1', expect.objectContaining({ findings: 'half done' }))
  })
})

describe('OpinionDesk (reception)', () => {
  const item: OpinionDeskItem = { id: 'o1', visit_id: 'v1', patient_id: 'p1', kind: 'see_specialist', patient_name: 'Test Patient', uhid: 'UH-1',
    doctor_id: 'd2', doctor_name: 'Heart', department_id: 'dep1', department_name: 'Cardiology', main_doctor_name: 'Gp', visit_needed: 'routine', ready: true, fee: '0.00' }
  const desk = (...items: OpinionDeskItem[]) => {
    useAuthStore.setState({ user: { role: 'receptionist' } } as never)
    svc.reception.mockResolvedValue(items)
    return wrap(<OpinionDesk />)
  }

  it('opens the token form filled in, with urgent priority for an urgent patient', async () => {
    const router = desk({ ...item, visit_needed: 'urgent' })
    fireEvent.click(await screen.findByRole('button', { name: 'Give urgent token' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/queue'))
    expect(router.state.location.state).toEqual({ newVisit: { patient_id: 'p1', doctor_id: 'd2', department_id: 'dep1', priority: 'urgent', reason: 'Dr. Heart asked to see the patient urgently' } })
  })

  it('books a later appointment for the same doctor', async () => {
    const router = desk(item)
    fireEvent.click(await screen.findByRole('button', { name: 'Book appointment' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/appointments'))
    expect(router.state.location.state.newVisit).toMatchObject({ patient_id: 'p1', doctor_id: 'd2', priority: 'normal' })
  })

  it('waits until the main doctor has closed the case', async () => {
    desk({ ...item, visit_needed: 'urgent', ready: false })
    expect(await screen.findByText('Waiting for Dr. Gp to close the case')).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('records a patient who declines, and bills a report review', async () => {
    desk(item, { ...item, id: 'o2', kind: 'to_bill', visit_needed: null, fee: '150.00' })
    fireEvent.click(await screen.findByRole('button', { name: 'Patient declines' }))
    fireEvent.change(screen.getByLabelText('Reason: Patient declines'), { target: { value: 'Cost' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm decline' }))
    await waitFor(() => expect(svc.patientDeclines).toHaveBeenCalledWith('o1', 'Cost'))
    expect(screen.getByText(/Reports reviewed by Dr. Heart · ₹150.00/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Add to bill' }))
    await waitFor(() => expect(svc.bill).toHaveBeenCalledWith('o2'))
  })
})

it('OpinionFeesCard saves the report review fee', async () => {
  svc.fees.mockResolvedValue({ review_fee: '0.00' })
  svc.setFees.mockResolvedValue({ review_fee: '100.00' })
  wrap(<OpinionFeesCard />)
  fireEvent.change(await screen.findByLabelText(/Reports only/), { target: { value: '100' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save fee' }))
  await waitFor(() => expect(svc.setFees).toHaveBeenCalledWith({ review_fee: '100' }))
})
