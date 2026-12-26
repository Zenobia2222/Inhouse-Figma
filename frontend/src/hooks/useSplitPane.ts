import { useEffect, useRef, useState } from 'react'

const SPLIT_STORAGE_KEY = 'protoforge_split_ratio_v2'
const SIDEBAR_STORAGE_KEY = 'protoforge_sidebar_open_v1'

export function useSplitPane() {
  // Collapsible Project -> Page sidebar state
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() => {
    const saved = localStorage.getItem(SIDEBAR_STORAGE_KEY)
    return saved === null ? true : saved === '1'
  })

  // Resizable split-pane ratio (left artboard canvas % of main stage)
  const [leftRatio, setLeftRatio] = useState<number>(() => {
    const saved = Number(localStorage.getItem(SPLIT_STORAGE_KEY))
    return saved >= 35 && saved <= 80 ? saved : 66
  })
  const splitContainerRef = useRef<HTMLDivElement | null>(null)
  const draggingRef = useRef(false)

  useEffect(() => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, sidebarOpen ? '1' : '0')
  }, [sidebarOpen])

  const startDragging = () => {
    draggingRef.current = true
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
  }

  // Draggable split-pane mouse handlers
  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current || !splitContainerRef.current) return
      const rect = splitContainerRef.current.getBoundingClientRect()
      const pct = ((e.clientX - rect.left) / rect.width) * 100
      const clamped = Math.min(80, Math.max(35, pct))
      setLeftRatio(clamped)
      localStorage.setItem(SPLIT_STORAGE_KEY, String(Math.round(clamped)))
    }
    const onUp = () => {
      draggingRef.current = false
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [])

  return { sidebarOpen, setSidebarOpen, leftRatio, splitContainerRef, startDragging }
}
