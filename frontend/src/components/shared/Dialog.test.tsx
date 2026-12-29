import { useState } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ConfirmDialog from './ConfirmDialog'
import Dialog from './Dialog'

afterEach(cleanup)

function Page({ onClose = () => {} }: { onClose?: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>open</button>
      {open && (
        <Dialog label="Order" closeOnBackdrop onClose={() => { setOpen(false); onClose() }}>
          <button>first</button><input aria-label="note" /><button>last</button>
        </Dialog>
      )}
    </>
  )
}
const start = () => { const button = screen.getByText('open'); button.focus(); fireEvent.click(button); return button }

it('moves the keyboard in, keeps it in and gives it back (HMS-R039)', () => {
  render(<Page />)
  const opener = start()
  const dialog = screen.getByRole('dialog', { name: 'Order' })
  expect(dialog).toHaveFocus()
  fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true })
  expect(screen.getByText('last')).toHaveFocus()
  fireEvent.keyDown(screen.getByText('last'), { key: 'Tab' })
  expect(screen.getByText('first')).toHaveFocus()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(opener).toHaveFocus()
})

it('does not close by a slip once something was typed', () => {
  const onClose = vi.fn()
  render(<Page onClose={onClose} />)
  start()
  const dialog = screen.getByRole('dialog')
  fireEvent.input(screen.getByLabelText('note'), { target: { value: 'x' } })
  fireEvent.keyDown(dialog, { key: 'Escape' })
  fireEvent.click(dialog.parentElement!)
  expect(onClose).not.toHaveBeenCalled()
})

it('closes on a click outside only, not inside', () => {
  render(<Page />)
  start()
  const dialog = screen.getByRole('dialog')
  fireEvent.click(dialog)
  expect(dialog).toBeInTheDocument()
  fireEvent.click(dialog.parentElement!)
  expect(dialog).not.toBeInTheDocument()
})

it('asks for a reason and cannot be left while saving', () => {
  const onConfirm = vi.fn(); const onClose = vi.fn()
  const props = { title: 'Undo?', confirmLabel: 'Undo it', askReason: 'Why?', onConfirm, onClose }
  const { rerender } = render(<ConfirmDialog {...props} />)
  expect(screen.getByLabelText('Why?')).toHaveFocus()
  expect(screen.getByText('Undo it')).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Why?'), { target: { value: ' came late ' } })
  fireEvent.click(screen.getByText('Undo it'))
  expect(onConfirm).toHaveBeenCalledWith('came late')
  rerender(<ConfirmDialog {...props} pending />)
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(onClose).not.toHaveBeenCalled()
})
