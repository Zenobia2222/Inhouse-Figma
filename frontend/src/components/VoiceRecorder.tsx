import React, { useEffect, useRef, useState } from 'react'
import { Loader2, Mic, Square } from 'lucide-react'
import { api } from '../api'

interface Props {
  disabled?: boolean
  onTranscribed: (text: string) => void
  onError: (msg: string) => void
}

const TARGET_SAMPLE_RATE = 16000
const MAX_DURATION_SEC = 60

function downsampleBuffer(buffer: Float32Array, sampleRate: number, outRate: number): Float32Array {
  if (outRate === sampleRate) return buffer
  const ratio = sampleRate / outRate
  const newLength = Math.round(buffer.length / ratio)
  const result = new Float32Array(newLength)
  let offsetResult = 0
  let offsetBuffer = 0
  while (offsetResult < result.length) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio)
    let accum = 0
    let count = 0
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
      accum += buffer[i]
      count++
    }
    result[offsetResult] = count > 0 ? accum / count : 0
    offsetResult++
    offsetBuffer = nextOffsetBuffer
  }
  return result
}

function encodeWav16kMono(chunks: Float32Array[], inputSampleRate: number): Blob {
  const totalLength = chunks.reduce((sum, c) => sum + c.length, 0)
  const merged = new Float32Array(totalLength)
  let offset = 0
  for (const c of chunks) {
    merged.set(c, offset)
    offset += c.length
  }
  const samples = downsampleBuffer(merged, inputSampleRate, TARGET_SAMPLE_RATE)
  const dataBytes = samples.length * 2
  const buffer = new ArrayBuffer(44 + dataBytes)
  const view = new DataView(buffer)

  const writeStr = (pos: number, str: string) => {
    for (let i = 0; i < str.length; i++) view.setUint8(pos + i, str.charCodeAt(i))
  }

  writeStr(0, 'RIFF')
  view.setUint32(4, 36 + dataBytes, true)
  writeStr(8, 'WAVE')
  writeStr(12, 'fmt ')
  view.setUint32(16, 16, true) // PCM chunk size
  view.setUint16(20, 1, true) // PCM format
  view.setUint16(22, 1, true) // Mono
  view.setUint32(24, TARGET_SAMPLE_RATE, true)
  view.setUint32(28, TARGET_SAMPLE_RATE * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true) // 16-bit
  writeStr(36, 'data')
  view.setUint32(40, dataBytes, true)

  let pos = 44
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(pos, s < 0 ? s * 0x8000 : s * 0x7fff, true)
    pos += 2
  }
  return new Blob([view], { type: 'audio/wav' })
}

export const VoiceRecorder: React.FC<Props> = ({ disabled, onTranscribed, onError }) => {
  const [recording, setRecording] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [elapsedSec, setElapsedSec] = useState(0)

  const streamRef = useRef<MediaStream | null>(null)
  const ctxRef = useRef<AudioContext | null>(null)
  const procRef = useRef<ScriptProcessorNode | null>(null)
  const chunksRef = useRef<Float32Array[]>([])
  const sampleRateRef = useRef<number>(48000)
  const timerRef = useRef<number | null>(null)

  const cleanupAudio = () => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current)
      timerRef.current = null
    }
    try {
      procRef.current?.disconnect()
    } catch {
      /* ignore */
    }
    try {
      ctxRef.current?.close()
    } catch {
      /* ignore */
    }
    streamRef.current?.getTracks().forEach((t) => t.stop())
    procRef.current = null
    ctxRef.current = null
    streamRef.current = null
  }

  useEffect(() => () => cleanupAudio(), [])

  const stopAndTranscribe = async () => {
    if (!recording) return
    setRecording(false)
    const chunks = chunksRef.current
    const sr = sampleRateRef.current
    cleanupAudio()

    if (!chunks.length) return
    setTranscribing(true)
    try {
      const wavBlob = encodeWav16kMono(chunks, sr)
      const res = await api.transcribeVoice(wavBlob)
      if (res.text) {
        onTranscribed(res.text)
      } else {
        onError('未识别到有效语音内容，请重试或改用文字输入')
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : '语音识别暂时不可用，请改用文字输入')
    } finally {
      setTranscribing(false)
      setElapsedSec(0)
    }
  }

  const startRecording = async () => {
    if (disabled || transcribing) return
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      onError('无法启动录音（当前环境需 HTTPS 或 localhost 并授予麦克风权限）')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      const ctx = new AudioCtx()
      const source = ctx.createMediaStreamSource(stream)
      const processor = ctx.createScriptProcessor(4096, 1, 1)

      chunksRef.current = []
      sampleRateRef.current = ctx.sampleRate
      processor.onaudioprocess = (ev) => {
        const input = ev.inputBuffer.getChannelData(0)
        chunksRef.current.push(new Float32Array(input))
      }

      source.connect(processor)
      processor.connect(ctx.destination)

      streamRef.current = stream
      ctxRef.current = ctx
      procRef.current = processor
      setRecording(true)
      setElapsedSec(0)

      const startTs = Date.now()
      timerRef.current = window.setInterval(() => {
        const sec = Math.floor((Date.now() - startTs) / 1000)
        setElapsedSec(sec)
        if (sec >= MAX_DURATION_SEC) {
          void stopAndTranscribe()
        }
      }, 300)
    } catch {
      cleanupAudio()
      onError('麦克风权限被拒绝或设备不可用，请改用文字输入')
    }
  }

  if (transcribing) {
    return (
      <button
        type="button"
        disabled
        title="正在转写语音..."
        className="pf-btn-accent-soft px-2.5 py-1.5 text-[11px] flex items-center gap-1.5 whitespace-nowrap shrink-0"
      >
        <Loader2 className="w-3.5 h-3.5 animate-spin" />
        转写中
      </button>
    )
  }

  if (recording) {
    return (
      <button
        type="button"
        onClick={stopAndTranscribe}
        title="点击停止录音并转写（16kHz WAV）"
        className="pf-pill-danger px-2.5 py-1.5 rounded-md text-[11px] font-mono flex items-center gap-1.5 cursor-pointer whitespace-nowrap shrink-0 animate-pulse"
      >
        <Square className="w-3 h-3 fill-current" />
        {elapsedSec}s / {MAX_DURATION_SEC}s
      </button>
    )
  }

  return (
    <button
      type="button"
      onClick={startRecording}
      disabled={disabled}
      title="语音口述需求（16kHz WAV 内网转写，追加至输入框）"
      className="pf-btn p-1.5 disabled:opacity-40 cursor-pointer shrink-0"
    >
      <Mic className="w-3.5 h-3.5" />
    </button>
  )
}
