import type { Page } from '@playwright/test'

/**
 * The buttons, links and fields of the page that a person cannot get to at this screen size: past the edge,
 * or cut off by a box that hides its overflow. A box that scrolls sideways by itself counts as reachable;
 * scrolling the whole page sideways does not, and is reported as "page scrolls sideways".
 */
export function unreachableControls(page: Page) {
  return page.evaluate(() => {
    const width = document.documentElement.clientWidth
    const content = document.querySelector('main > div:last-child')
    const bad: string[] = []
    if (content && content.scrollWidth > content.clientWidth + 2) bad.push('page scrolls sideways')
    for (const el of document.querySelectorAll<HTMLElement>('main button, main a[href], main input, main select, main textarea')) {
      const box = el.getBoundingClientRect()
      if (!box.width || !box.height) continue
      const past = box.right > width + 1 || box.left < -1
      let cut = false
      let scrolls = false
      for (let up = el.parentElement; up && up !== content; up = up.parentElement) {
        const overflow = getComputedStyle(up).overflowX
        if (/auto|scroll/.test(overflow) && up.scrollWidth > up.clientWidth) { scrolls = true; break }
        if (/hidden|clip/.test(overflow) && box.right > up.getBoundingClientRect().right + 2) cut = true
      }
      if (cut || (past && !scrolls)) bad.push(el.getAttribute('aria-label') || el.title || el.textContent?.trim() || el.tagName)
    }
    return [...new Set(bad)]
  })
}
