import { useEffect, useRef, useState } from 'react'

/** A-27: draw a signature with a finger, stylus or mouse; reports a PNG data URL once something is drawn. */
export default function SignaturePad({ onChange }: { onChange: (dataUrl: string | null) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const drawing = useRef(false)
  const [empty, setEmpty] = useState(true)

  useEffect(() => {
    const ctx = canvas.current?.getContext('2d')
    if (!ctx) return
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, canvas.current!.width, canvas.current!.height)
    ctx.lineWidth = 2
    ctx.lineCap = 'round'
    ctx.strokeStyle = '#111827'
  }, [])

  const point = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const el = canvas.current!
    const rect = el.getBoundingClientRect()
    return { x: ((e.clientX - rect.left) * el.width) / (rect.width || el.width),
             y: ((e.clientY - rect.top) * el.height) / (rect.height || el.height) }
  }

  const start = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const ctx = canvas.current?.getContext('2d')
    if (!ctx) return
    drawing.current = true
    canvas.current!.setPointerCapture?.(e.pointerId)
    const { x, y } = point(e)
    ctx.beginPath()
    ctx.moveTo(x, y)
  }

  const move = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const ctx = canvas.current?.getContext('2d')
    if (!drawing.current || !ctx) return
    const { x, y } = point(e)
    ctx.lineTo(x, y)
    ctx.stroke()
    if (empty) setEmpty(false)
  }

  const end = () => {
    if (!drawing.current) return
    drawing.current = false
    if (!empty) onChange(canvas.current!.toDataURL('image/png'))
  }

  const clear = () => {
    const ctx = canvas.current?.getContext('2d')
    if (ctx) {
      ctx.fillStyle = '#ffffff'
      ctx.fillRect(0, 0, canvas.current!.width, canvas.current!.height)
    }
    setEmpty(true)
    onChange(null)
  }

  return (
    <div className="space-y-1">
      <canvas ref={canvas} width={480} height={160} aria-label="Signature pad"
        className="w-full max-w-md touch-none rounded border border-gray-300 bg-white"
        onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerLeave={end} />
      <button type="button" onClick={clear} className="text-xs underline">Clear signature</button>
    </div>
  )
}
