import axios, { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import apiClient from './apiClient'

const answer = (config: Parameters<AxiosAdapter>[0], status: number, data: unknown = {}) => {
  const response = { status, data, config, headers: {}, statusText: '' } as AxiosResponse
  return status < 400 ? Promise.resolve(response) : Promise.reject(new AxiosError('no', undefined, config, null, response))
}

const asha = { id: 'asha', email: '', fullName: 'Asha', role: 'nurse', tenantSchema: 't', hospitalName: 'H', mustChangePassword: false }

describe('renewing a session (HMS-R025)', () => {
  const refresh = vi.spyOn(axios, 'post')
  const originalAdapter = apiClient.defaults.adapter
  beforeEach(() => {
    refresh.mockReset()
    useAuthStore.setState({ accessToken: 'old', user: asha, sessionExpired: false })
    useAuthStore.setState({ setToken: (accessToken: string) => useAuthStore.setState({ accessToken }) })
    apiClient.defaults.adapter = config => answer(config, config.headers.Authorization === 'Bearer new' ? 200 : 401)
  })
  afterEach(() => { apiClient.defaults.adapter = originalAdapter; useAuthStore.setState({ accessToken: null, user: null }) })
  const refused = (status?: number) => new AxiosError('no', undefined, undefined, null,
    status ? { status, data: {}, headers: {}, statusText: '', config: {} } as AxiosResponse : undefined)

  it('renews once for a page that asks for ten lists at the same time', async () => {
    refresh.mockImplementation(() => new Promise(resolve => setTimeout(() => resolve({ data: { access_token: 'new' } }), 10)))
    const answers = await Promise.all(Array.from({ length: 10 }, (_, i) => apiClient.get(`/list/${i}`)))
    expect(answers.every(a => a.status === 200)).toBe(true)
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(refresh).toHaveBeenCalledWith('/api/v1/auth/refresh', { user_id: 'asha' })     // HMS-R055: who this tab is; the token is in the cookie
  })

  it.each([429, 502, undefined])('stays signed in when renewing fails with %s, and tries again later', async status => {
    refresh.mockRejectedValueOnce(refused(status))
    await expect(apiClient.get('/list')).rejects.toBeInstanceOf(AxiosError)
    expect(useAuthStore.getState()).toMatchObject({ sessionExpired: false, user: asha })
    refresh.mockResolvedValueOnce({ data: { access_token: 'new' } })
    await expect(apiClient.get('/list')).resolves.toMatchObject({ status: 200 })
  })

  it('ends the session when the server refuses the refresh token', async () => {
    refresh.mockRejectedValue(refused(401))
    await expect(apiClient.get('/list')).rejects.toBeInstanceOf(AxiosError)
    expect(useAuthStore.getState().sessionExpired).toBe(true)
  })

  it('does not sign a person in again who signed out meanwhile', async () => {
    refresh.mockImplementation(async () => { useAuthStore.setState({ accessToken: null, user: null }); return { data: { access_token: 'new' } } })
    await expect(apiClient.get('/list')).rejects.toBeInstanceOf(AxiosError)
    expect(useAuthStore.getState()).toMatchObject({ accessToken: null, sessionExpired: false })
  })

  it('a wrong password on the sign-in page is not an ended session (HMS-R069)', async () => {
    for (const tokens of [{ accessToken: null, user: null }, { accessToken: 'old', user: asha }]) {
      useAuthStore.setState(tokens)
      await expect(apiClient.post('/auth/login', {})).rejects.toBeInstanceOf(AxiosError)
      expect(useAuthStore.getState()).toMatchObject({ ...tokens, sessionExpired: false })
    }
    expect(refresh).not.toHaveBeenCalled()
  })
})
