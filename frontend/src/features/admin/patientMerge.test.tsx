import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PatientMergePage from './PatientMergePage'
import { patientService } from '@/services/patientService'
import { patientMergeService } from '@/services/patientMergeService'
import type { Patient } from '@/types/common'

vi.mock('@/services/patientService', () => ({ patientService: { list: vi.fn() } }))
vi.mock('@/services/patientMergeService', () => ({
  patientMergeService: { preview: vi.fn(), merge: vi.fn(), list: vi.fn(), undo: vi.fn() },
}))
const patients = vi.mocked(patientService)
const svc = vi.mocked(patientMergeService)

const p = (id: string, uhid: string) => ({ id, uhid, first_name: 'Test', last_name: id, phone: '', is_active: true }) as unknown as Patient

function wrap() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><PatientMergePage /></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  svc.list.mockResolvedValue([])
})
afterEach(cleanup)

async function pick(title: string, uhid: string, patient: Patient) {
  patients.list.mockResolvedValueOnce([patient])
  fireEvent.change(screen.getByLabelText(`${title} UHID`), { target: { value: uhid } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Find' })[title === 'Duplicate' ? 0 : 1])
  await screen.findByText(new RegExp(`· ${uhid}`))
}

describe('PatientMergePage', () => {
  it('previews, needs a reason and a confirmation, then merges', async () => {
    svc.preview.mockResolvedValue({ source_patient_id: 'a', source_uhid: 'UH-1', target_patient_id: 'b', target_uhid: 'UH-2',
      counts: { visits: 2, patient_allergies_deactivated: 1 } })
    svc.merge.mockResolvedValue({} as never)
    wrap()
    await pick('Duplicate', 'UH-1', p('a', 'UH-1'))
    await pick('Keep', 'UH-2', p('b', 'UH-2'))
    await screen.findByText('2 visits')
    expect(screen.getByText('1 duplicate allergies switched off')).toBeTruthy()
    const button = screen.getByRole('button', { name: 'Merge' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Reason for merging'), { target: { value: 'registered twice' } })
    expect(button.disabled).toBe(true)
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button)
    await waitFor(() => expect(svc.merge).toHaveBeenCalledWith({ source_patient_id: 'a', target_patient_id: 'b', reason: 'registered twice' }))
  })

  it('refuses the same record twice', async () => {
    wrap()
    await pick('Duplicate', 'UH-1', p('a', 'UH-1'))
    await pick('Keep', 'UH-1', p('a', 'UH-1'))
    expect(screen.getByText('Choose two different patients.')).toBeTruthy()
    expect(svc.preview).not.toHaveBeenCalled()
  })

  it('undoes a past merge with a reason', async () => {
    svc.list.mockResolvedValue([{ id: 'm1', source_patient_id: 'a', target_patient_id: 'b', source_uhid: 'UH-1', target_uhid: 'UH-2',
      reason: 'dup', status: 'MERGED', merged_at: '2026-12-24T08:00:00Z', counts: {} }])
    svc.undo.mockResolvedValue({} as never)
    wrap()
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    fireEvent.change(screen.getByLabelText('Reason for undoing'), { target: { value: 'different people' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm undo' }))
    await waitFor(() => expect(svc.undo).toHaveBeenCalledWith('m1', 'different people'))
  })
})
