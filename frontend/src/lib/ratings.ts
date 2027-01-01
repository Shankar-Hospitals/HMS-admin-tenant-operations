/** HMS-R049: the words for a patient's rating of a visit, best first. */
export const RATINGS = [
  { value: 5, label: 'Very good' }, { value: 4, label: 'Good' }, { value: 3, label: 'Fair' }, { value: 2, label: 'Poor' }, { value: 1, label: 'Very poor' },
]
export const ratingLabel = (value: number | null) => RATINGS.find(r => r.value === value)?.label ?? 'Not rated'
