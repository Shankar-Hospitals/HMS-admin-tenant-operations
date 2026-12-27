import { expect, type Page } from '@playwright/test'

/** Picks the pharmacy location in the dispensing workspace. With a single location the page has already picked it. */
export async function chooseLocation(page: Page, locationId: string): Promise<void> {
  const picker = page.getByLabel('Dispense from')
  await expect(picker.locator(`option[value="${locationId}"]`)).toBeAttached()
  if (await picker.isEnabled()) await picker.selectOption(locationId)
  await expect(picker).toHaveValue(locationId)
}
