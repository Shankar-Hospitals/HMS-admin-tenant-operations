/**
 * A-59: a picture with the doctor's drawing on top. The doctor draws on their own copy (``onDraw``) and the patient
 * window shows the same strokes; points are fractions of the picture, so both sizes line up.
 */
import { useRef, useState } from 'react'
import type { ShownPicture, Stroke } from './channel'

export default function PictureBoard({ picture, strokes, onDraw, maxHeight, maxWidth }: {
  picture: ShownPicture
  strokes: Stroke[]
  onDraw?: (strokes: Stroke[]) => void
  /** CSS lengths; the picture grows or shrinks to fit without changing shape. */
  maxHeight: string
  maxWidth: string
}) {
  const [ratio, setRatio] = useState(1)
  const current = useRef<Stroke | null>(null)
  const point = (e: React.PointerEvent): [number, number] => {
    const box = e.currentTarget.getBoundingClientRect()
    return [(e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height]
  }
  const extend = (e: React.PointerEvent) => {
    if (!current.current) return
    const done = strokes.slice(0, -1)
    current.current = [...current.current, point(e)]
    onDraw?.([...done, current.current])
  }
  return (
    <figure className="text-center">
      <div className="relative inline-block" style={{ width: `min(${maxWidth}, calc(${maxHeight} * ${ratio}))` }}>
        <img src={picture.image} alt={picture.title} draggable={false} className="block w-full"
          onLoad={e => setRatio(e.currentTarget.naturalWidth / e.currentTarget.naturalHeight)} />
        <svg viewBox="0 0 1 1" preserveAspectRatio="none" data-testid="drawing"
          className={`absolute inset-0 w-full h-full ${onDraw ? 'cursor-crosshair touch-none' : ''}`}
          onPointerDown={onDraw && (e => {
            e.currentTarget.setPointerCapture?.(e.pointerId)
            current.current = [point(e)]
            onDraw([...strokes, current.current])
          })}
          onPointerMove={onDraw && extend}
          onPointerUp={onDraw && (() => { current.current = null })}
          onPointerCancel={onDraw && (() => { current.current = null })}>
          {strokes.map((stroke, i) => (
            // A single tap is a one-point line, drawn as a dot by the round cap.
            <polyline key={i} points={[...stroke, stroke[stroke.length - 1]].map(p => p.join(',')).join(' ')}
              fill="none" stroke="#dc2626" strokeWidth={onDraw ? 4 : 8} strokeLinecap="round" strokeLinejoin="round"
              vectorEffect="non-scaling-stroke" />
          ))}
        </svg>
      </div>
      {picture.credit && <figcaption className="text-xs text-gray-600">{picture.credit}</figcaption>}
    </figure>
  )
}
