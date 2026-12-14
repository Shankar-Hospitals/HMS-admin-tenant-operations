/**
 * A-48: publish the hospital's privacy notice (English and the local language). Each publish is a new version;
 * patients are asked again at their next registration or visit.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { consentService } from '@/services/consentService'

export default function PrivacyNoticeCard() {
  const qc = useQueryClient()
  const { data: notices = [] } = useQuery({ queryKey: ['privacy-notices'], queryFn: consentService.listNotices })
  const current = notices[0]
  const [editing, setEditing] = useState(false)
  const [textEn, setTextEn] = useState('')
  const [language, setLanguage] = useState('')
  const [textLocal, setTextLocal] = useState('')
  const publish = useMutation({
    mutationFn: () => consentService.publish({
      text_en: textEn.trim(),
      local_language: language.trim() || undefined,
      text_local: textLocal.trim() || undefined,
    }),
    onSuccess: () => {
      setEditing(false)
      qc.invalidateQueries({ queryKey: ['privacy-notices'] })
      qc.invalidateQueries({ queryKey: ['privacy-notice'] })
    },
  })
  const start = () => {
    setTextEn(current?.text_en ?? '')
    setLanguage(current?.local_language ?? '')
    setTextLocal(current?.text_local ?? '')
    setEditing(true)
  }
  const localPairOk = !!language.trim() === !!textLocal.trim()

  return (
    <section aria-label="Privacy notice" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold text-gray-900">Privacy notice</h2>
        {!editing && (
          <button type="button" onClick={start} className="text-primary hover:underline text-sm">
            {current ? 'Publish a new version' : 'Publish the notice'}
          </button>
        )}
      </div>
      {current ? (
        <p className="text-gray-600">Version {current.version}, published {new Date(current.published_at).toLocaleDateString()}.</p>
      ) : (
        <p className="text-amber-700">No notice published. Registration does not ask patients for consent until you publish one.</p>
      )}
      {editing && (
        <div className="space-y-2">
          <label className="block text-xs font-medium text-gray-700" htmlFor="notice-en">Notice in English</label>
          <textarea id="notice-en" value={textEn} onChange={e => setTextEn(e.target.value)} rows={6}
            className="w-full border border-gray-300 rounded-lg px-3 py-2" />
          <div className="grid grid-cols-[8rem_1fr] gap-2 items-start">
            <div>
              <label className="block text-xs font-medium text-gray-700" htmlFor="notice-lang">Language code</label>
              <input id="notice-lang" value={language} onChange={e => setLanguage(e.target.value.toLowerCase())}
                placeholder="e.g. kn" maxLength={3} className="w-full border border-gray-300 rounded-lg px-2 py-1" />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-700" htmlFor="notice-local">Notice in the local language</label>
              <textarea id="notice-local" value={textLocal} onChange={e => setTextLocal(e.target.value)} rows={6}
                className="w-full border border-gray-300 rounded-lg px-3 py-2" />
            </div>
          </div>
          <p className="text-xs text-gray-500">Publishing creates a new version. Every patient is asked again at their next visit.</p>
          {!localPairOk && <p className="text-xs text-red-700">Give both the language code and the local text, or neither.</p>}
          {publish.isError && <p role="alert" className="text-xs text-red-700">Could not publish the notice.</p>}
          <div className="flex gap-2">
            <button type="button" onClick={() => setEditing(false)} className="border border-gray-300 px-3 py-1.5 rounded-lg">Cancel</button>
            <button type="button" disabled={textEn.trim().length < 20 || !localPairOk || publish.isPending}
              onClick={() => publish.mutate()} className="bg-primary text-white px-3 py-1.5 rounded-lg disabled:opacity-50">
              Publish
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
