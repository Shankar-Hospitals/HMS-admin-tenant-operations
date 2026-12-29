import apiClient from '@/services/apiClient'

/** Opens a stored file in a new tab. The file needs the staff login, so it is fetched first. */
export async function openFile(path: string): Promise<void> {
  const tab = window.open('', '_blank')
  try {
    const { data } = await apiClient.get<Blob>(path, { responseType: 'blob' })
    const url = URL.createObjectURL(data)
    if (tab) tab.location.href = url
    setTimeout(() => URL.revokeObjectURL(url), 60_000)
  } catch (error) {
    tab?.close()
    throw error
  }
}
