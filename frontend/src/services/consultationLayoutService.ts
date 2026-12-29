import apiClient from './apiClient'

/** HMS-R035: the consultation screen the signed-in doctor works with. */
export type ConsultationLayout = 'classic' | 'notes_first'

export const consultationLayoutService = {
  get: () => apiClient.get<{ layout: ConsultationLayout }>('/doctors/me/consultation-layout').then(r => r.data.layout),
  set: (layout: ConsultationLayout) =>
    apiClient.put<{ layout: ConsultationLayout }>('/doctors/me/consultation-layout', { layout }).then(r => r.data.layout),
}
