import { useState, type FormEvent } from 'react'
import { Eye, EyeOff } from 'lucide-react'
import { useLogin } from './useLogin'
import { loginErrorMessage } from './loginError'

// No form library: this is the first screen, and the libraries are a quarter of what it would have to load (HMS-R041).
export default function LoginPage() {
  const { mutate: login, isPending, error } = useLogin()
  const [passwordVisible, setPasswordVisible] = useState(false)

  const [values, setValues] = useState({ login_id: '', password: '' })
  const [submitted, setSubmitted] = useState(false)
  const errors = submitted ? {
    login_id: values.login_id ? '' : 'Enter your email or username',
    password: values.password.length >= 6 ? '' : 'Password must be at least 6 characters',
  } : { login_id: '', password: '' }

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setSubmitted(true)
    // Read from the form: a browser that fills in a saved password does not always tell React.
    const form = new FormData(event.currentTarget)
    const typed = { login_id: String(form.get('login_id') ?? ''), password: String(form.get('password') ?? '') }
    setValues(typed)
    if (typed.login_id && typed.password.length >= 6) login(typed)
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50">
      <div className="w-full max-w-md">
        {/* Header */}
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-16 h-16 rounded-2xl bg-primary mb-4">
            <svg className="w-8 h-8 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
            </svg>
          </div>
          <h1 className="text-2xl font-bold text-gray-900">Smart Hospital OPD</h1>
          <p className="text-sm text-gray-500 mt-1">Sign in to your hospital account</p>
        </div>

        {/* Card */}
        <div className="bg-white rounded-2xl shadow-sm border border-gray-200 p-8">
          <form onSubmit={onSubmit} className="space-y-5" noValidate>
            {/* Email or Username */}
            <div>
              <label htmlFor="login-email-or-username" className="block text-sm font-medium text-gray-700 mb-1.5">
                Email or Username
              </label>
              <input id="login-email-or-username"
                name="login_id"
                value={values.login_id}
                onChange={e => setValues(v => ({ ...v, login_id: e.target.value }))}
                aria-invalid={!!errors.login_id}
                type="text"
                autoComplete="username"
                className="w-full px-3.5 py-2.5 rounded-lg border border-gray-300 text-sm focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary transition"
                placeholder="you@hospital.in or your username"
              />
              {errors.login_id && (
                <p className="mt-1 text-xs text-red-600">{errors.login_id}</p>
              )}
            </div>

            {/* Password */}
            <div>
              <label htmlFor="login-password" className="block text-sm font-medium text-gray-700 mb-1.5">
                Password
              </label>
              <div className="relative">
                <input id="login-password"
                  name="password"
                  value={values.password}
                  onChange={e => setValues(v => ({ ...v, password: e.target.value }))}
                  aria-invalid={!!errors.password}
                  type={passwordVisible ? 'text' : 'password'}
                  autoComplete="current-password"
                  className="w-full px-3.5 py-2.5 pr-11 rounded-lg border border-gray-300 text-sm focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary transition"
                  placeholder="••••••••"
                />
                <button
                  type="button"
                  onClick={() => setPasswordVisible(visible => !visible)}
                  aria-label={passwordVisible ? 'Hide password' : 'Show password'}
                  title={passwordVisible ? 'Hide password' : 'Show password'}
                  className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-gray-500 hover:text-gray-700 focus:outline-none focus:ring-2 focus:ring-primary"
                >
                  {passwordVisible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {errors.password && (
                <p className="mt-1 text-xs text-red-600">{errors.password}</p>
              )}
            </div>

            {/* Server error */}
            {error && (
              <div className="rounded-lg bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-700">
                {loginErrorMessage(error)}
              </div>
            )}

            {/* Submit */}
            <button
              type="submit"
              disabled={isPending}
              className="w-full py-2.5 px-4 rounded-lg bg-primary text-white text-sm font-semibold hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed transition"
            >
              {isPending ? 'Signing in…' : 'Sign in'}
            </button>
          </form>
        </div>

        <p className="text-center text-xs text-gray-400 mt-6">
          Shankar Super Speciality Hospital — Smart OPD System
        </p>
      </div>
    </div>
  )
}
