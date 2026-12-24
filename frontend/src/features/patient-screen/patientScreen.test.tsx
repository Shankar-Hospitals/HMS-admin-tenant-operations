import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PatientScreenPage from './PatientScreenPage'
import PatientScreenControl from './PatientScreenControl'
import { NOTICE, clearScreen, usePatientScreen } from './patientScreenStore'
import { PATIENT_SCREEN_PATH, type PatientPrescriptionView } from './channel'
import { useAuthStore } from '@/features/auth/authStore'

vi.mock('./usePatientScreenSetting', () => ({ usePatientScreenSetting: () => ({ hospitalOn: true, active: true }) }))
vi.mock('@/hooks/useTenantBranding', () => ({
  useTenantBranding: () => ({ hospitalName: 'Test Hospital', logoUrl: null }),
}))

const view: PatientPrescriptionView = {
  visit_id: 'visit-1', patient_name: 'Asha Patient', doctor_name: 'Dr Test', language: 'kn',
  medicines: [
    { medicine: 'Dolo', strength: '650 mg', dose: '1 tab', frequency: '1-0-½-0', timing: 'After Food', route: 'oral',
      duration: '5 days', translation: { frequency: 'ಬೆಳಿಗ್ಗೆ 1' } },
    { medicine: 'Omez', dose: '1', frequency: 'OD', timing: 'N/A', duration: '7 days' },
  ],
  lab_tests: [{ test_name: 'Complete blood count', notes: 'Fasting' }],
  instructions: 'Drink plenty of water',
}
const show = () => act(() => usePatientScreen.getState().showPrescription(view))

beforeEach(() => {
  act(() => { clearScreen(); usePatientScreen.setState({ open: false, showing: null, notice: null, roomOff: false }) })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('A-58 patient screen', () => {
  it('starts on the hospital logo and tells the doctor it is open', async () => {
    render(<><PatientScreenControl /><PatientScreenPage /></>)
    expect(await screen.findByRole('heading', { name: 'Test Hospital' })).toBeTruthy()
    expect(await screen.findByText(/showing the hospital logo/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Open patient screen' })).toBeNull()
  })

  it('shows the prescription in plain words, then hides it', async () => {
    render(<><PatientScreenControl /><PatientScreenPage /></>)
    show()
    expect(await screen.findByRole('heading', { name: 'Prescription for Asha Patient' })).toBeTruthy()
    expect(screen.getByText('Morning').nextSibling?.textContent).toBe('1')
    expect(screen.getByText('Afternoon').nextSibling?.textContent).toBe('None')
    expect(screen.getByText('Evening').nextSibling?.textContent).toBe('½')
    expect(screen.getByText('1 tab, After Food, for 5 days')).toBeTruthy()
    expect(screen.getByText('1, Once a day, for 7 days')).toBeTruthy()
    expect(screen.getByText('ಬೆಳಿಗ್ಗೆ 1').getAttribute('lang')).toBe('kn')
    expect(screen.getByText('Complete blood count (Fasting)')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Hide prescription' }))
    await waitFor(() => expect(screen.queryByText(/Asha Patient/)).toBeNull())
  })

  it('shows the name, the time they came in and a running timer, under the prescription too', async () => {
    const entered = new Date(Date.now() - 65_000).toISOString()
    render(<PatientScreenPage />)
    act(() => usePatientScreen.getState().showPatient({ visit_id: 'visit-1', name: 'Asha Patient', entered_at: entered }))
    expect(await screen.findByRole('heading', { name: 'Asha Patient' })).toBeTruthy()
    expect(screen.getByText(/In the room since \d/)).toBeTruthy()
    const first = screen.getByRole('timer').textContent
    expect(first).toMatch(/^1:0\d$/)
    await waitFor(() => expect(screen.getByRole('timer').textContent).not.toBe(first))
    show()
    await screen.findByRole('heading', { name: 'Prescription for Asha Patient' })
    expect(screen.getByRole('timer')).toBeTruthy()
    // another visit's prescription does not carry this patient's timer
    act(() => usePatientScreen.getState().showPrescription({ ...view, visit_id: 'visit-2' }))
    await waitFor(() => expect(screen.queryByRole('timer')).toBeNull())
  })

  it('a window opened after Display gets the waiting prescription', async () => {
    show()
    render(<PatientScreenPage />)
    expect(await screen.findByRole('heading', { name: 'Prescription for Asha Patient' })).toBeTruthy()
  })

  it.each([
    ['the doctor signs out', () => { useAuthStore.setState({ accessToken: 'x' }); useAuthStore.getState().logout() }],
    ['the session expires', () => { useAuthStore.setState({ accessToken: 'x' }); useAuthStore.getState().markSessionExpired() }],
  ])('goes back to the logo when %s', async (_name, action) => {
    render(<PatientScreenPage />)
    show()
    await screen.findByText(/Asha Patient/)
    act(action)
    await waitFor(() => expect(screen.queryByText(/Asha Patient/)).toBeNull())
  })

  it('moves the window to the second display', async () => {
    const patientWindow = { moveTo: vi.fn(), resizeTo: vi.fn() }
    const open = vi.spyOn(window, 'open').mockReturnValue(patientWindow as never)
    const own = { availLeft: 0, availTop: 0, availWidth: 1366, availHeight: 728 }
    const second = { availLeft: 1366, availTop: 0, availWidth: 1920, availHeight: 1040 }
    vi.stubGlobal('getScreenDetails', vi.fn().mockResolvedValue({ screens: [own, second], currentScreen: own }))
    render(<PatientScreenControl />)
    fireEvent.click(screen.getByRole('button', { name: 'Open patient screen' }))
    await waitFor(() => expect(patientWindow.moveTo).toHaveBeenCalledWith(1366, 0))
    expect(patientWindow.resizeTo).toHaveBeenCalledWith(1920, 1040)
    expect(open.mock.calls[0][0]).toBe(PATIENT_SCREEN_PATH)
  })

  it('explains what to do when the pop-up is blocked, there is one display, or it cannot be placed', async () => {
    render(<PatientScreenControl />)
    const press = () => fireEvent.click(screen.getByRole('button', { name: 'Open patient screen' }))
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    press()
    expect(await screen.findByText(NOTICE.blocked)).toBeTruthy()
    open.mockReturnValue({} as never)
    press()   // jsdom has no getScreenDetails
    expect(await screen.findByText(NOTICE.manual)).toBeTruthy()
    vi.stubGlobal('screen', { isExtended: false })
    press()
    expect(await screen.findByText(NOTICE.oneDisplay)).toBeTruthy()
  })
})
