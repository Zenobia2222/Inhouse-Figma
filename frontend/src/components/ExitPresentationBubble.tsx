import { useRef, useState } from 'react'
import { GripVertical } from 'lucide-react'

export function ExitPresentationBubble({ onExit }: { onExit: () => void }) {
  const [position, setPosition] = useState({ left: '100vw', top: '16px' })
  const drag = useRef({ startX: 0, startY: 0, left: 0, top: 0, moved: false })

  return (
    <button
      type="button"
      aria-keyshortcuts="Escape"
      title="点击退出演示（Esc），拖动可移动"
      className="fixed z-50 flex h-11 w-28 touch-none select-none items-center justify-center gap-1.5 rounded-full border border-white/25 bg-slate-900/90 text-sm font-medium text-white shadow-lg cursor-grab active:cursor-grabbing hover:bg-slate-900 focus-visible:ring-2 focus-visible:ring-blue-500"
      style={{
        left: `clamp(0.5rem, ${position.left}, 100vw - 7.5rem)`,
        top: `clamp(0.5rem, ${position.top}, 100dvh - 3.25rem)`,
      }}
      onPointerDown={event => {
        if (!event.isPrimary || event.button !== 0) return
        const { left, top } = event.currentTarget.getBoundingClientRect()
        drag.current = { startX: event.clientX, startY: event.clientY, left, top, moved: false }
        event.currentTarget.setPointerCapture(event.pointerId)
      }}
      onPointerMove={event => {
        if (!event.isPrimary || !event.currentTarget.hasPointerCapture(event.pointerId)) return
        const state = drag.current
        const deltaX = event.clientX - state.startX
        const deltaY = event.clientY - state.startY
        if (!state.moved && Math.hypot(deltaX, deltaY) < 5) return
        state.moved = true
        setPosition({ left: `${state.left + deltaX}px`, top: `${state.top + deltaY}px` })
      }}
      onPointerUp={event => {
        if (!event.isPrimary || !event.currentTarget.hasPointerCapture(event.pointerId)) return
        const { startX, startY, moved } = drag.current
        if (!moved && Math.hypot(event.clientX - startX, event.clientY - startY) < 5) onExit()
      }}
      onClick={event => {
        if (event.detail === 0) onExit()
      }}
    >
      <GripVertical className="size-4 text-slate-300" />
      退出演示
    </button>
  )
}
