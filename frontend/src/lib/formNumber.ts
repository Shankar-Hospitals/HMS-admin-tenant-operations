import { z } from 'zod'

export const numberRangeMessage = (min: number, max: number, whole = false) =>
  `Enter a ${whole ? 'whole ' : ''}number from ${min} to ${max}`

/** A number typed into a form field, with one plain message for anything outside the allowed range. */
export const formNumber = (min: number, max: number, whole = false) => {
  const error = numberRangeMessage(min, max, whole)
  const schema = z.coerce.number({ error }).min(min, { error }).max(max, { error })
  return whole ? schema.int({ error }) : schema
}
