/** The day as YYYY-MM-DD on this computer's clock. `toISOString()` gives the day in London, which is yesterday until 05:30 in India. */
export const localDay = (day: Date = new Date()) => day.toLocaleDateString('en-CA')
