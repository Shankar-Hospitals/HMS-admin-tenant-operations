/** HMS-R047: the look of buttons, fields and cards on the public booking pages: larger than at the desk, for phones. */
export const BUTTON = 'rounded-lg bg-primary px-4 py-2.5 text-sm font-medium text-white hover:bg-primary/90 disabled:opacity-50'
export const QUIET = 'rounded-lg border border-gray-300 bg-white px-4 py-2.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50'
export const FIELD = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2.5 text-base'
export const CARD = 'rounded-xl border border-gray-200 bg-white p-4 space-y-3'
export const rupees = (value: string | number) =>
  new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: Number(value) % 1 ? 2 : 0 }).format(Number(value))
