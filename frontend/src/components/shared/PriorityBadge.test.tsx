import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import PriorityBadge from './PriorityBadge'

afterEach(cleanup)

it('names every priority offered at the desk, and an ordinary patient only where asked', () => {
  const text = (priority?: string, showNormal?: boolean) => {
    const { container, unmount } = render(<PriorityBadge priority={priority} showNormal={showNormal} />)
    const shown = container.textContent
    unmount()
    return shown
  }
  expect(['emergency', 'urgent', 'pregnant', 'disabled', 'senior_citizen', 'normal', undefined].map(p => text(p)))
    .toEqual(['Emergency', 'Urgent', 'Pregnant', 'Disabled', 'Senior citizen', '', ''])
  expect(text('normal', true)).toBe('Normal')
})
