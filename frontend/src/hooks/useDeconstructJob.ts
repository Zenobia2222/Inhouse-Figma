import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { DeconstructExtractOut } from '../types'
import {
  createDeconstructJobController,
  type DeconstructJobController,
  type DeconstructJobState,
} from '../utils/deconstructNodes'

export interface UseDeconstructJobOptions {
  open: boolean
  projectId: string | null
  sourceHash: string | null
  getLocalEditVersion: () => number
  onResult: (result: DeconstructExtractOut) => void
  onSkippedDueToLocalEdit: (result: DeconstructExtractOut) => void
  onError: (message: string, errorCode?: string | null) => void
  onCancelled: () => void
}

export function useDeconstructJob({
  open,
  projectId,
  sourceHash,
  getLocalEditVersion,
  onResult,
  onSkippedDueToLocalEdit,
  onError,
  onCancelled,
}: UseDeconstructJobOptions) {
  const [jobState, setJobState] = useState<DeconstructJobState>({
    extracting: false,
    activeJobId: null,
    connectionState: 'idle',
    progressSteps: [],
    currentStageLabel: '',
  })
  const [elapsedSec, setElapsedSec] = useState(0)

  const latestRef = useRef({
    open,
    projectId,
    sourceHash,
    getLocalEditVersion,
    onResult,
    onSkippedDueToLocalEdit,
    onError,
    onCancelled,
  })
  latestRef.current = {
    open,
    projectId,
    sourceHash,
    getLocalEditVersion,
    onResult,
    onSkippedDueToLocalEdit,
    onError,
    onCancelled,
  }

  const controllerRef = useRef<DeconstructJobController | null>(null)
  if (!controllerRef.current) {
    controllerRef.current = createDeconstructJobController(api, {
      getContext: () => ({
        open: latestRef.current.open,
        projectId: latestRef.current.projectId,
        sourceHash: latestRef.current.sourceHash,
        localEditVersion: latestRef.current.getLocalEditVersion(),
      }),
      onStateChange: (next) => setJobState(next),
      onResult: (res) => latestRef.current.onResult(res),
      onSkippedDueToLocalEdit: (res) => latestRef.current.onSkippedDueToLocalEdit(res),
      onError: (msg, code) => latestRef.current.onError(msg, code),
      onCancelled: () => latestRef.current.onCancelled(),
    })
  }

  useEffect(() => {
    if (!jobState.extracting) return
    const started = Date.now()
    setElapsedSec(0)
    const timer = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - started) / 1000))
    }, 500)
    return () => window.clearInterval(timer)
  }, [jobState.extracting, jobState.activeJobId])

  useEffect(() => {
    if (!open) {
      controllerRef.current?.reset(true)
    }
  }, [open])

  useEffect(() => {
    controllerRef.current?.reset(true)
  }, [projectId, sourceHash])

  useEffect(() => {
    return () => {
      controllerRef.current?.reset(true)
    }
  }, [])

  const startExtract = useCallback(() => {
    const pid = latestRef.current.projectId
    const hash = latestRef.current.sourceHash
    if (!pid || !hash) return
    void controllerRef.current?.start(pid, hash)
  }, [])

  const cancelExtract = useCallback(() => {
    void controllerRef.current?.cancel()
  }, [])

  const resetJob = useCallback((cancelActive = true) => {
    controllerRef.current?.reset(cancelActive)
  }, [])

  return {
    extracting: jobState.extracting,
    activeJobId: jobState.activeJobId,
    connectionState: jobState.connectionState,
    progressSteps: jobState.progressSteps,
    currentStageLabel: jobState.currentStageLabel,
    elapsedSec,
    startExtract,
    cancelExtract,
    resetJob,
  }
}
