import axios from 'axios'
import { noteFailure, noteReached } from '@/lib/connectionStore'
import { useAuthStore } from '@/features/auth/authStore'

const apiClient = axios.create({
  baseURL: '/api/v1',
  // HMS-R055: on signing in, the refresh token comes as a cookie and not in the answer.
  headers: { 'Content-Type': 'application/json', 'X-Session-Cookie': '1' },
})

// Attach JWT on every request
apiClient.interceptors.request.use((config) => {
  const token = useAuthStore.getState().accessToken
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

/** The server refused the refresh token itself. Too many requests, a server error or no connection is not a refusal. */
function sessionRefused(reason: unknown): boolean {
  const status = axios.isAxiosError(reason) ? reason.response?.status : undefined
  return status !== undefined && status >= 400 && status < 500 && status !== 408 && status !== 429
}

// HMS-R025: a page asks for several lists at once. They share one refresh, so that a hospital behind one internet
// address does not use up its sign-in limit when many sessions renew together.
let refreshing: Promise<string> | null = null
function refreshAccess(userId: string): Promise<string> {
  // The cookie is the browser's: the server refuses it when somebody else has signed in from another tab since.
  refreshing ??= axios.post('/api/v1/auth/refresh', { user_id: userId })
    .then(({ data }) => {
      // Signed out, or signed in as someone else, while the answer was on its way: leave that alone.
      if (useAuthStore.getState().user?.id !== userId) throw new Error('The session changed')
      useAuthStore.getState().setToken(data.access_token)
      return data.access_token as string
    })
    .finally(() => { refreshing = null })
  return refreshing
}

// On 401, attempt silent refresh then retry once; if the server refuses the refresh token, mark session expired
apiClient.interceptors.response.use(
  (response) => { noteReached(); return response },
  async (error) => {
    noteFailure(error)
    const originalRequest = error.config
    // A wrong password is not an ended session: the sign-in page says so itself.
    if (error.response?.status === 401 && !originalRequest._retry && originalRequest.url !== '/auth/login') {
      originalRequest._retry = true
      const { user, markSessionExpired } = useAuthStore.getState()
      if (!user) {
        markSessionExpired()
        return Promise.reject(error)
      }
      try {
        const accessToken = await refreshAccess(user.id)
        originalRequest.headers.Authorization = `Bearer ${accessToken}`
      } catch (reason) {
        // Otherwise the session is kept: the next request tries again.
        if (sessionRefused(reason)) markSessionExpired()
        return Promise.reject(error)
      }
      return apiClient(originalRequest)
    }
    return Promise.reject(error)
  },
)

export default apiClient
