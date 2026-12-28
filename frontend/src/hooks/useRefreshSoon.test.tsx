import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useRefreshSoon } from './useRefreshSoon'

describe('useRefreshSoon', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('turns several live updates into one refresh, and refreshes again for a later one', () => {
    const refresh = vi.fn()
    const { result } = renderHook(() => useRefreshSoon(refresh))
    act(() => { result.current(); result.current(); result.current() })
    expect(refresh).not.toHaveBeenCalled()
    act(() => { vi.advanceTimersByTime(2_500) })
    expect(refresh).toHaveBeenCalledTimes(1)
    act(() => { result.current(); vi.advanceTimersByTime(2_500) })
    expect(refresh).toHaveBeenCalledTimes(2)
  })

  it('does nothing once the page is closed', () => {
    const refresh = vi.fn()
    const { result, unmount } = renderHook(() => useRefreshSoon(refresh))
    result.current()
    unmount()
    vi.advanceTimersByTime(3_000)
    expect(refresh).not.toHaveBeenCalled()
  })
})
