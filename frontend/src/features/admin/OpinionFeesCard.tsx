/** A-64: what a specialist opinion costs. */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { opinionService, type OpinionFees } from '@/services/opinionService'

export default function OpinionFeesCard() {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['opinion-fees'], queryFn: opinionService.fees })
  const [review, setReview] = useState('')
  const [visit, setVisit] = useState('')
  const load = (fees: OpinionFees) => { setReview(String(fees.review_fee)); setVisit(fees.visit_fee == null ? '' : String(fees.visit_fee)) }
  useEffect(() => { if (data) load(data) }, [data])
  const save = useMutation({
    mutationFn: () => opinionService.setFees({ review_fee: review.trim() || '0', visit_fee: visit.trim() || null }),
    onSuccess: fees => { qc.setQueryData(['opinion-fees'], fees); load(fees) },
  })
  if (!data) return null
  return (
    <section aria-label="Specialist opinion fees" className="space-y-3 rounded-xl border border-gray-200 bg-white p-5 text-sm">
      <h2 className="font-semibold text-gray-900">Specialist opinion fees</h2>
      <label className="flex flex-wrap items-center gap-2 text-gray-700">Reports only (₹)
        <input type="number" min={0} step="0.01" value={review} onChange={e => setReview(e.target.value)} className="w-28 rounded border border-gray-300 px-2 py-1" />
      </label>
      <label className="flex flex-wrap items-center gap-2 text-gray-700">When the specialist sees the patient (₹)
        <input type="number" min={0} step="0.01" value={visit} placeholder="Doctor's fee" onChange={e => setVisit(e.target.value)} className="w-28 rounded border border-gray-300 px-2 py-1" />
      </label>
      <p className="text-xs text-gray-500">Leave the second box empty to charge each specialist's own consultation fee. Reception adds the fee to the bill.</p>
      <div className="flex items-center gap-2">
        <button type="button" disabled={save.isPending} onClick={() => save.mutate()} className="rounded bg-primary px-3 py-1.5 text-white disabled:opacity-50">Save fees</button>
        {save.isSuccess && <span role="status" className="text-xs text-emerald-700">Saved</span>}
        {save.isError && <span role="alert" className="text-xs text-red-700">Could not save the fees</span>}
      </div>
    </section>
  )
}
