import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuthStore } from '@/features/auth/authStore'
import { consultationLayoutService, type ConsultationLayout } from '@/services/consultationLayoutService'

/**
 * HMS-R035: which consultation screen the signed-in doctor works with. Kept on the server, so it follows the doctor to
 * every room. The classic screen is used until the choice is known, and for anyone who is not a doctor.
 */
export function useConsultationLayout() {
  const qc = useQueryClient()
  const { role, id } = useAuthStore(s => s.user) ?? {}
  const queryKey = ['consultation-layout', id]
  const { data } = useQuery({ queryKey, queryFn: consultationLayoutService.get, enabled: role === 'doctor', staleTime: Infinity, retry: false })
  const change = useMutation({
    mutationFn: (layout: ConsultationLayout) => consultationLayoutService.set(layout),
    onSuccess: layout => qc.setQueryData(queryKey, layout),
  })
  const notesFirst = data === 'notes_first'
  return {
    notesFirst,
    canChoose: data !== undefined,
    toggle: () => change.mutate(notesFirst ? 'classic' : 'notes_first'),
    saving: change.isPending,
    failed: change.isError,
  }
}
