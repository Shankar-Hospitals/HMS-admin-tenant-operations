import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { uhidSettingsService, type UhidSettings } from '@/services/uhidSettingsService'

/** A-21: UHID format (prefix, separator, digits) and the next number in the series. */
export default function UhidSettingsCard() {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['uhid-settings'], queryFn: uhidSettingsService.get })
  const [prefix, setPrefix] = useState('')
  const [separator, setSeparator] = useState('-')
  const [digits, setDigits] = useState(5)
  const [nextNumber, setNextNumber] = useState('')
  useEffect(() => {
    if (data) { setPrefix(data.prefix); setSeparator(data.separator); setDigits(data.digits) }
  }, [data])
  const save = useMutation({
    mutationFn: () => uhidSettingsService.put({
      prefix: prefix.trim(), separator, digits, next_number: nextNumber ? Number(nextNumber) : undefined,
    }),
    onSuccess: (next: UhidSettings) => { qc.setQueryData(['uhid-settings'], next); setNextNumber('') },
  })
  if (!data) return null
  const preview = `${prefix.trim()}${separator}${String(Number(nextNumber) || data.next_number).padStart(digits, '0')}`
  const error = (save.error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  return (
    <section className="rounded-xl border border-gray-200 bg-white p-5 space-y-3">
      <h2 className="font-semibold text-gray-900">Patient UHID</h2>
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <label className="text-gray-700">Prefix
          <input aria-label="UHID prefix" value={prefix} maxLength={10} onChange={e => setPrefix(e.target.value)}
            className="mt-1 block w-28 rounded-md border px-3 py-2" />
        </label>
        <label className="text-gray-700">Separator
          <select aria-label="UHID separator" value={separator} onChange={e => setSeparator(e.target.value)}
            className="mt-1 block rounded-md border bg-white px-3 py-2">
            <option value="-">-</option><option value="/">/</option><option value="">none</option>
          </select>
        </label>
        <label className="text-gray-700">Digits
          <input aria-label="UHID digits" type="number" min={3} max={9} value={digits}
            onChange={e => setDigits(Number(e.target.value))} className="mt-1 block w-20 rounded-md border px-3 py-2" />
        </label>
        <label className="text-gray-700">Continue from number
          <input aria-label="Next UHID number" type="number" min={data.next_number} value={nextNumber}
            placeholder={String(data.next_number)} onChange={e => setNextNumber(e.target.value)}
            className="mt-1 block w-32 rounded-md border px-3 py-2" />
        </label>
        <button onClick={() => save.mutate()} disabled={save.isPending || !prefix.trim()}
          className="rounded-md bg-blue-600 px-4 py-2 font-medium text-white disabled:opacity-50">Save</button>
      </div>
      <p className="text-sm text-gray-600">Next patient gets <span className="font-mono font-semibold">{preview}</span></p>
      <p className="text-xs text-gray-500">The number can only move forward. Existing UHIDs are not changed.</p>
      {error ? <p role="alert" className="text-xs text-red-700">{typeof error === 'string' ? error : 'Could not save'}</p> : null}
    </section>
  )
}
