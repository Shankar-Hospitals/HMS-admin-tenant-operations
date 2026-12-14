/** A-51: the hospital's second language and its translated prescription instructions. */
import apiClient from './apiClient'

export type TranslationKind = 'medicine' | 'frequency' | 'timing' | 'route' | 'label'

export interface LanguageOption { code: string; name: string; native_name: string }
export interface LanguageSettings { second_language: string | null; supported: LanguageOption[] }
export interface StandardKey { kind: TranslationKind; source_key: string; description: string }
export interface Translation { id: string; language: string; kind: TranslationKind; source_key: string; text: string }
export interface TranslationCatalogue {
  language: string
  standard_keys: StandardKey[]
  translations: Translation[]
  missing: Partial<Record<TranslationKind, string[]>>
}

export const translationService = {
  settings: () => apiClient.get<LanguageSettings>('/translations/settings').then(r => r.data),
  setSecondLanguage: (second_language: string | null) =>
    apiClient.put<LanguageSettings>('/translations/settings', { second_language }).then(r => r.data),
  catalogue: () => apiClient.get<TranslationCatalogue>('/translations').then(r => r.data),
  upsert: (data: { language: string; kind: TranslationKind; source_key: string; text: string }) =>
    apiClient.put<Translation>('/translations', data).then(r => r.data),
  remove: (id: string) => apiClient.delete(`/translations/${id}`),
}
