import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import VitalFlags from './VitalFlags'
import type { VitalFlag } from '@/types/common'

const spo2: VitalFlag = { field: 'spo2', label: 'SpO2', value: 88, unit: '%', direction: 'low', limit: 92, text: 'SpO2 88 %, below 92' }
const bp: VitalFlag = { field: 'bp_systolic', label: 'Systolic BP', value: 190, unit: 'mmHg', direction: 'high', limit: 179, text: 'Systolic BP 190 mmHg, above 179' }

afterEach(cleanup)

describe('A-49 abnormal vitals marker', () => {
  it('shows nothing without flags', () => {
    const { container } = render(<VitalFlags flags={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows a compact red marker for queues with every flag in its label', () => {
    render(<VitalFlags flags={[spo2, bp]} compact />)
    const marker = screen.getByRole('img', { name: /abnormal vitals/i })
    expect(marker).toHaveTextContent('2 vitals')
    expect(marker).toHaveAccessibleName('Abnormal vitals: SpO2 88 %, below 92; Systolic BP 190 mmHg, above 179')
    expect(marker.className).toContain('bg-red-600')
  })

  it('lists each flag in the consultation header', () => {
    render(<VitalFlags flags={[spo2]} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Abnormal vitals: SpO2 88 % (below 92)')
  })
})
