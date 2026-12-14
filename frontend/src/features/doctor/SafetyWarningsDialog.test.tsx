import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SafetyWarningsDialog from './SafetyWarningsDialog'
import { itemsNeedingReason, reasonsComplete } from './safetyWarnings'
import type { SafetyWarning } from '@/services/clinicalService'

afterEach(cleanup)

const minor: SafetyWarning = {
  type: 'interaction', severity: 'minor', blocking: false, item_index: 0, other_index: 1,
  medicine: 'Omez', other: 'Clopilet', source: 'this_prescription',
}
const major: SafetyWarning = {
  type: 'interaction', severity: 'major', blocking: true, item_index: 0, other_index: 1,
  medicine: 'Warf', other: 'Ecosprin', source: 'this_prescription', note: 'Bleeding risk',
}

describe('SafetyWarningsDialog', () => {
  it('lets the doctor save past minor warnings without a reason', () => {
    const onConfirm = vi.fn()
    render(<SafetyWarningsDialog warnings={[minor]} onCancel={vi.fn()} onConfirm={onConfirm} />)
    expect(screen.queryByRole('textbox')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Save prescription' }))
    expect(onConfirm).toHaveBeenCalledWith({})
  })

  it('needs a reason for a major interaction; a reason on either item of the pair is enough', () => {
    expect(itemsNeedingReason([major, minor])).toEqual([0])
    expect(reasonsComplete([major], {})).toBe(false)
    expect(reasonsComplete([major], { 1: 'Cardiology advised' })).toBe(true)

    const onCancel = vi.fn()
    render(<SafetyWarningsDialog warnings={[major]} onCancel={onCancel} onConfirm={vi.fn()} />)
    expect(screen.getByText('Bleeding risk')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Prescribe anyway' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reason for Warf'), { target: { value: '   ' } })
    expect(screen.getByRole('button', { name: 'Prescribe anyway' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Back to prescription' }))
    expect(onCancel).toHaveBeenCalled()
  })
})
