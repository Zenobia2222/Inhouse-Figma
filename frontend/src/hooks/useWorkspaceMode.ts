import { useCallback, useRef, useState } from 'react'
import type { PreviewCanvasHandle } from '../components/PreviewCanvas'
import type { WorkspaceMode } from '../types'

export function useWorkspaceMode() {
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>('define')
  const [lastNonPresentMode, setLastNonPresentMode] = useState<'define' | 'edit'>('define')
  const [pendingPatchCount, setPendingPatchCount] = useState(0)
  const [pendingModeSwitch, setPendingModeSwitch] = useState<WorkspaceMode | null>(null)
  const [savingModeSwitch, setSavingModeSwitch] = useState(false)
  const previewCanvasRef = useRef<PreviewCanvasHandle | null>(null)

  const applyWorkspaceMode = useCallback((next: WorkspaceMode) => {
    if (next !== 'present') {
      setLastNonPresentMode(next)
    }
    setWorkspaceMode(next)
  }, [])

  const handleRequestWorkspaceMode = useCallback(
    (next: WorkspaceMode) => {
      if (next === workspaceMode) return
      if (workspaceMode === 'edit' && pendingPatchCount > 0) {
        setPendingModeSwitch(next)
        return
      }
      applyWorkspaceMode(next)
    },
    [workspaceMode, pendingPatchCount, applyWorkspaceMode],
  )

  const cancelModeSwitch = () => setPendingModeSwitch(null)

  const discardAndSwitch = () => {
    if (!pendingModeSwitch) return
    const target = pendingModeSwitch
    previewCanvasRef.current?.discardPendingPatches()
    setPendingModeSwitch(null)
    applyWorkspaceMode(target)
  }

  const saveAndSwitch = async () => {
    if (!pendingModeSwitch) return
    const target = pendingModeSwitch
    setSavingModeSwitch(true)
    try {
      const ok = await previewCanvasRef.current?.savePendingPatches()
      if (ok) {
        setPendingModeSwitch(null)
        applyWorkspaceMode(target)
      }
    } finally {
      setSavingModeSwitch(false)
    }
  }

  return {
    workspaceMode, lastNonPresentMode, pendingPatchCount, setPendingPatchCount, previewCanvasRef,
    applyWorkspaceMode, handleRequestWorkspaceMode, pendingModeSwitch, savingModeSwitch,
    cancelModeSwitch, discardAndSwitch, saveAndSwitch,
  }
}
