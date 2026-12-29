import type { PharmacyDispenseItem } from '@/services/pharmacyService'

export interface LineChoice { give: string; outside: string }

const amount = (value: string | number | null | undefined) => Number(value || 0)

/** Give what is prescribed as far as stock goes. A controlled medicine is given in full or not at all. */
export function suggestedChoice(line: PharmacyDispenseItem): LineChoice {
  const wanted = amount(line.prescribed_quantity)
  const stock = amount(line.in_stock)
  const give = stock >= wanted ? wanted : line.is_controlled_drug ? 0 : stock
  return { give: String(give), outside: '0' }
}

export const owed = (line: PharmacyDispenseItem, choice?: LineChoice) => Math.max(0, choice
  ? amount(line.prescribed_quantity) - amount(choice.give) - amount(choice.outside)
  : amount(line.prescribed_quantity) - amount(line.internal_confirmed_quantity) - amount(line.outside_purchase_quantity))

/** Why a line cannot be confirmed as entered, or null. The server checks the same rules. */
export function lineProblem(line: PharmacyDispenseItem, choice: LineChoice): string | null {
  const [give, outside, wanted] = [amount(choice.give), amount(choice.outside), amount(line.prescribed_quantity)]
  if (!(give >= 0 && outside >= 0)) return 'Enter a quantity of 0 or more'
  if (give + outside > wanted) return `More than the ${wanted} prescribed`
  if (give > amount(line.in_stock)) return `Only ${amount(line.in_stock)} in stock`
  if (line.is_controlled_drug && give > 0 && give < wanted) return 'Controlled medicine: give the full quantity or none'
  return null
}
