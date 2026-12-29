import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClientProvider } from '@tanstack/react-query'
import { createQueryClient } from '@/lib/queryClient'
import { PATIENT_SCREEN_PATH } from '@/features/patient-screen/channel'
import './index.css'

// A-58: the patient window never loads the staff app: no API calls, no doctor-side code, no staff dialogs.
const Root = React.lazy(() => window.location.pathname === PATIENT_SCREEN_PATH
  ? import('@/features/patient-screen/PatientScreenPage')
  : import('./App'))

const queryClient = createQueryClient()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <React.Suspense fallback={null}>
        <Root />
      </React.Suspense>
    </QueryClientProvider>
  </React.StrictMode>,
)
