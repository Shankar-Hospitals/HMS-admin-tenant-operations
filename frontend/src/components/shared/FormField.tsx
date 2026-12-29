import { cloneElement, isValidElement, useId, type ReactElement, type ReactNode } from 'react'

const FIELDS = ['input', 'select', 'textarea']

/**
 * A label, its field and the field's error, tied together (HMS-R033): a click on the label reaches the field,
 * and a screen reader says the label, that the value is wrong and why. The field must be a direct child.
 */
export default function FormField({ label, error, children, labelClassName = 'block text-sm font-medium text-gray-700 mb-1' }: {
  label: ReactNode
  error?: string
  children: ReactNode
  labelClassName?: string
}) {
  const id = useId()
  let fieldId: string | undefined
  const tied = (Array.isArray(children) ? children : [children]).map((child: ReactNode, i: number) => {
    if (fieldId || !isValidElement(child) || !FIELDS.includes(child.type as string)) return child
    const field = child as ReactElement<{ id?: string; 'aria-invalid'?: boolean; 'aria-describedby'?: string }>
    fieldId = field.props.id ?? id
    return cloneElement(field, { key: field.key ?? i, id: fieldId, ...(error && { 'aria-invalid': true, 'aria-describedby': `${id}-error` }) })
  })
  return (
    <div>
      <label htmlFor={fieldId} className={labelClassName}>{label}</label>
      {Array.isArray(children) ? tied : tied[0]}
      {error && <p id={`${id}-error`} className="text-xs text-red-600 mt-0.5">{error}</p>}
    </div>
  )
}
