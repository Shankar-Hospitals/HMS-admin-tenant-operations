import { Suspense } from 'react'
import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { PageLoading } from '@/components/shared/PageLoading'
import { lazyPage } from './lazyPage'

it('shows that a screen is loading, then the screen (HMS-R041)', async () => {
  const Page = lazyPage(async () => ({ default: () => <p>queue</p> }))
  render(<Suspense fallback={<PageLoading />}><Page /></Suspense>)
  expect(screen.getByRole('status')).toHaveTextContent('Loading')
  expect(await screen.findByText('queue')).toBeInTheDocument()
})

it('offers a reload when the file is gone after an update', async () => {
  const Page = lazyPage(() => Promise.reject(new TypeError('Failed to fetch dynamically imported module')))
  render(<Suspense fallback={<PageLoading />}><Page /></Suspense>)
  expect(await screen.findByRole('alert')).toHaveTextContent('HMS may have been updated')
  expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
})
