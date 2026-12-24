/** A-59: the hospital's approved pictures for the patient screen. */
import apiClient from './apiClient'

export type PictureStatus = 'PENDING' | 'APPROVED' | 'RETIRED'

export interface PatientPicture {
  id: string
  title: string
  icd10_codes: string[]
  source: string
  licence: string
  credit?: string | null
  status: PictureStatus
  approved_at?: string | null
  created_at: string
}

export interface PictureSuggestion {
  id: string
  status: 'pending' | 'done' | 'failed'
  pictures: PatientPicture[]
}

export interface PictureUpload {
  title: string
  icd10_codes: string
  source: string
  licence: string
  credit: string
  file: File
}

export const patientPictureService = {
  list: (params: { status?: PictureStatus; codes?: string[] }) =>
    apiClient.get<PatientPicture[]>('/patient-pictures', { params, paramsSerializer: { indexes: null } }).then(r => r.data),

  upload: (data: PictureUpload) => {
    const form = new FormData()
    Object.entries(data).forEach(([key, value]) => form.append(key, value))
    return apiClient.post<PatientPicture>('/patient-pictures', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then(r => r.data)
  },

  approve: (id: string) => apiClient.post<PatientPicture>(`/patient-pictures/${id}/approve`).then(r => r.data),
  retire: (id: string) => apiClient.post<PatientPicture>(`/patient-pictures/${id}/retire`).then(r => r.data),

  /** A-60: asks the hospital's local model which approved pictures fit the notes; poll `suggestion` for the answer. */
  suggest: (notes: string) =>
    apiClient.post<PictureSuggestion>('/patient-pictures/suggestions', { notes }).then(r => r.data),
  suggestion: (id: string) =>
    apiClient.get<PictureSuggestion>(`/patient-pictures/suggestions/${id}`).then(r => r.data),

  /** The image as a data URL: it needs the staff login, which an <img src> and the patient window do not have. */
  image: async (id: string): Promise<string> => {
    const { data } = await apiClient.get<Blob>(`/patient-pictures/${id}/image`, { responseType: 'blob' })
    return new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result as string)
      reader.onerror = () => reject(reader.error)
      reader.readAsDataURL(data)
    })
  },
}
