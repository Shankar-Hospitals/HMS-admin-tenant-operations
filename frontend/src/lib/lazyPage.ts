import { lazy, type ComponentType } from 'react'
import { CannotLoad } from '@/components/shared/PageLoading'

/** HMS-R041: a screen whose code is fetched when it is first opened. */
export function lazyPage(load: () => Promise<{ default: ComponentType }>) {
  return lazy(() => load().catch(() => ({ default: CannotLoad })))
}
