import { useMutation } from '@tanstack/react-query'
import { labService } from '@/services/labService'

/** Opens the uploaded report file of a lab order (HMS-R016). */
export default function LabReportButton({ orderId }: { orderId: string }) {
  const open = useMutation({ mutationFn: () => labService.openReport(orderId) })
  return (
    <span className="inline-flex items-center gap-2 text-xs">
      <button type="button" disabled={open.isPending} onClick={() => open.mutate()} className="text-blue-600 hover:underline disabled:opacity-50">
        {open.isPending ? 'Opening…' : 'View Report'}
      </button>
      {open.isError && <span role="alert" className="text-red-700">The report could not be opened. Try again.</span>}
    </span>
  )
}
