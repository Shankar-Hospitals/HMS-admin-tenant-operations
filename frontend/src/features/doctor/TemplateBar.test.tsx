import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import TemplateBar from './TemplateBar'
import { templateService, type ClinicalTemplate } from '@/services/templateService'

vi.mock('@/services/templateService', () => ({
  templateService: { list: vi.fn(), create: vi.fn(), apply: vi.fn() },
}))

const fever: ClinicalTemplate = {
  id: 't1', kind: 'rx_set', name: 'Viral fever', scope: 'own', content: {}, is_active: true,
}
const shared: ClinicalTemplate = {
  id: 't2', kind: 'order_set', name: 'Fever workup', scope: 'department', content: {}, is_active: true,
}
const note: ClinicalTemplate = {
  id: 't3', kind: 'consultation', name: 'URTI note', scope: 'own', content: {}, is_active: true,
}

function renderBar(props: Partial<React.ComponentProps<typeof TemplateBar>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <TemplateBar kinds={['rx_set', 'order_set']} label="Rx sets" onInsert={vi.fn()} {...props} />
    </QueryClientProvider>,
  )
}

afterEach(cleanup)
beforeEach(() => {
  vi.mocked(templateService.list).mockResolvedValue([fever, shared, note])
  vi.mocked(templateService.create).mockReset()
})

describe('TemplateBar', () => {
  it('lists only the requested kinds and inserts the chosen template', async () => {
    const onInsert = vi.fn().mockResolvedValue('Added 2 medicines.')
    renderBar({ onInsert })
    await screen.findByRole('option', { name: /Viral fever/ })
    expect(screen.getByRole('option', { name: /Fever workup — Order set \(department\)/ })).toBeTruthy()
    expect(screen.queryByRole('option', { name: /URTI note/ })).toBeNull()

    fireEvent.change(screen.getByLabelText('Rx sets'), { target: { value: 't1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Insert' }))
    await waitFor(() => expect(onInsert).toHaveBeenCalledWith(fever))
    expect(await screen.findByRole('status')).toHaveProperty('textContent', 'Added 2 medicines.')
  })

  it('saves the current form as a personal template', async () => {
    vi.mocked(templateService.create).mockResolvedValue({ ...fever, id: 't9', name: 'My set' })
    renderBar({ saveKind: 'rx_set', saveLabel: 'Save as Rx set', buildContent: () => ({ items: [{ medicine_name: 'X' }] }) })
    fireEvent.click(screen.getByRole('button', { name: 'Save as Rx set' }))
    fireEvent.change(screen.getByLabelText('Template name'), { target: { value: '  My set ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(templateService.create).toHaveBeenCalledWith({
      kind: 'rx_set', name: 'My set', content: { items: [{ medicine_name: 'X' }] },
    }))
    expect(await screen.findByRole('status')).toHaveProperty('textContent', 'Saved “My set”.')
  })

  it('does not save when the form has nothing to save', async () => {
    renderBar({ saveKind: 'rx_set', saveLabel: 'Save as Rx set', buildContent: () => 'Add at least one medicine first.' })
    fireEvent.click(screen.getByRole('button', { name: 'Save as Rx set' }))
    fireEvent.change(screen.getByLabelText('Template name'), { target: { value: 'Empty' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('status')).toHaveProperty('textContent', 'Add at least one medicine first.')
    expect(templateService.create).not.toHaveBeenCalled()
  })
})
