/** HMS-R047: times of the booking page are the hospital's, wherever the reader is. */
export const timeIn = (timeZone: string, at: string) =>
  new Date(at).toLocaleTimeString('en-IN', { timeZone, hour: 'numeric', minute: '2-digit', hour12: true })

export const dayIn = (timeZone: string, at: string) =>
  new Date(at).toLocaleDateString('en-IN', { timeZone, weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })

/** A plain date (YYYY-MM-DD), not a moment. */
export const dayName = (day: string) => dayIn('UTC', `${day}T00:00:00Z`)

export const addDays = (day: string, days: number) =>
  new Date(Date.parse(`${day}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10)
