import React, { useEffect, useRef, useState } from 'react'
import {
  Blocks,
  Check,
  ImagePlus,
  Loader2,
  Pencil,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { ElementKind, SharedElement } from '../types'

interface ElementLibraryModalProps {
  open: boolean
  mode: 'pick' | 'manage'
  initialSelectedIds: string[]
  onClose: () => void
  onConfirmPick: (elements: SharedElement[]) => void
  onOpenDeconstruct?: () => void
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void
}

const CATEGORIES = ['全部', '临床场景', '查询筛选', '数据展示', '表单浮层', '流程审批', '表格列表', '反馈引导', '通用控件']

export const ElementLibraryModal: React.FC<ElementLibraryModalProps> = ({
  open,
  mode,
  initialSelectedIds,
  onClose,
  onConfirmPick,
  onOpenDeconstruct,
  onToast,
}) => {
  const [elements, setElements] = useState<SharedElement[]>([])
  const [loading, setLoading] = useState(false)
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('全部')
  const [selectedIds, setSelectedIds] = useState<string[]>(initialSelectedIds)

  // Editor drawer state
  const [editing, setEditing] = useState<SharedElement | null>(null)
  const [creating, setCreating] = useState(false)
  const [formName, setFormName] = useState('')
  const [formCategory, setFormCategory] = useState('通用控件')
  const [formDesc, setFormDesc] = useState('')
  const [formAppearance, setFormAppearance] = useState('')
  const [formEffect, setFormEffect] = useState('')
  const [formInteraction, setFormInteraction] = useState('')
  const [formBaseWidth, setFormBaseWidth] = useState('')
  const [formBaseHeight, setFormBaseHeight] = useState('')
  const [formElementKind, setFormElementKind] = useState<'' | ElementKind>('')
  const [formHash, setFormHash] = useState('')
  const [formPreviewUrl, setFormPreviewUrl] = useState('')
  const [uploading, setUploading] = useState(false)
  const [saving, setSaving] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const fetchElements = async () => {
    setLoading(true)
    try {
      const list = await api.listElements(search.trim() || undefined, category)
      setElements(list)
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载共享图元库失败', 'error')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (open) {
      setSelectedIds(initialSelectedIds)
      fetchElements()
    }
    // Intentionally sync selection and fetch only on open/category changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, category])

  useEffect(() => {
    if (!open) return
    const timer = window.setTimeout(fetchElements, 220)
    return () => window.clearTimeout(timer)
    // Debounce search queries only; open/category refreshes are handled above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search])

  if (!open) return null

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const openCreateForm = () => {
    setEditing(null)
    setCreating(true)
    setFormName('')
    setFormCategory('通用控件')
    setFormDesc('')
    setFormAppearance('')
    setFormEffect('')
    setFormInteraction('')
    setFormBaseWidth('')
    setFormBaseHeight('')
    setFormElementKind('')
    setFormHash('')
    setFormPreviewUrl('')
  }

  const openEditForm = (el: SharedElement) => {
    setCreating(false)
    setEditing(el)
    setFormName(el.name)
    setFormCategory(el.category)
    setFormDesc(el.description)
    setFormAppearance(el.appearance_desc || '')
    setFormEffect(el.effect_desc || '')
    setFormInteraction(el.interaction_desc || '')
    setFormBaseWidth(el.base_width ? String(el.base_width) : '')
    setFormBaseHeight(el.base_height ? String(el.base_height) : '')
    setFormElementKind(el.element_kind || '')
    setFormHash(el.image_hash)
    setFormPreviewUrl(`${el.image_url}?variant=display`)
  }

  const closeForm = () => {
    setCreating(false)
    setEditing(null)
  }

  const handleFileUpload = async (file: File) => {
    setUploading(true)
    try {
      const out = await api.uploadElementImage(file)
      setFormHash(out.image_hash)
      setFormPreviewUrl(out.image_url)
      onToast('示意图已按 SHA-256 不可变写入 NAS 图元池', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '图片上传失败', 'error')
    } finally {
      setUploading(false)
    }
  }

  const handleSaveForm = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!formName.trim() || !formDesc.trim() || !formHash) {
      onToast('请完整填写图元名称、交互说明并上传示意图', 'error')
      return
    }
    setSaving(true)
    try {
      const optPayload = {
        appearance_desc: formAppearance.trim() || undefined,
        effect_desc: formEffect.trim() || undefined,
        interaction_desc: formInteraction.trim() || undefined,
        base_width: formBaseWidth ? Math.max(1, Math.round(Number(formBaseWidth))) : null,
        base_height: formBaseHeight ? Math.max(1, Math.round(Number(formBaseHeight))) : null,
        element_kind: formElementKind || null,
      }
      if (editing) {
        await api.updateElement(editing.id, {
          name: formName.trim(),
          category: formCategory,
          description: formDesc.trim(),
          image_hash: formHash,
          ...optPayload,
        })
        onToast('图元更新成功（历史 Demo 不受影响）', 'success')
      } else {
        await api.createElement({
          name: formName.trim(),
          category: formCategory,
          description: formDesc.trim(),
          image_hash: formHash,
          ...optPayload,
        })
        onToast('新图元已发布至全员共享库', 'success')
      }
      closeForm()
      await fetchElements()
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存图元失败', 'error')
    } finally {
      setSaving(false)
    }
  }

  const handleQuickKindChange = async (el: SharedElement, nextVal: '' | ElementKind) => {
    try {
      const updated = await api.updateElement(el.id, { element_kind: nextVal || null })
      setElements((prev) => prev.map((x) => (x.id === el.id ? updated : x)))
      onToast(
        `已更新「${el.name}」定型为：${nextVal === 'texture' ? '贴图' : nextVal === 'control' ? '控件' : '未定性(按控件处理)'}`,
        'success',
      )
    } catch (err) {
      onToast(err instanceof Error ? err.message : '更新图元定型失败', 'error')
    }
  }

  const handleDelete = async (el: SharedElement) => {
    if (!window.confirm(`确定删除共享图元「${el.name}」？（走软删除，不影响历史已生成的 Demo）`)) {
      return
    }
    try {
      await api.deleteElement(el.id)
      setSelectedIds((prev) => prev.filter((id) => id !== el.id))
      onToast('图元已软删除', 'info')
      await fetchElements()
    } catch (err) {
      onToast(err instanceof Error ? err.message : '删除失败', 'error')
    }
  }

  const handleConfirm = () => {
    const picked = elements.filter((e) => selectedIds.includes(e.id))
    onConfirmPick(picked)
    onClose()
  }

  const showForm = creating || editing !== null

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 lg:p-8">
      <div className="w-full max-w-5xl h-[84vh] rounded-2xl bg-[#0e121d] border border-white/12 shadow-2xl shadow-black/80 flex flex-col overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 border-b border-white/[0.08] flex items-center justify-between gap-4 shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-indigo-500/15 border border-indigo-400/30 flex items-center justify-center">
              <Blocks className="w-4 h-4 text-indigo-300" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-white">全员共享图元资源库</h2>
              <p className="text-xs text-slate-400">
                全员可读可建，仅创建人可改删 · 图片按 SHA-256 不可变存储，保障历史 Demo 永不断链
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {!showForm && onOpenDeconstruct && (
              <button
                type="button"
                onClick={onOpenDeconstruct}
                className="px-3 py-1.5 rounded-xl bg-white/[0.07] hover:bg-white/[0.12] border border-white/15 text-slate-100 text-xs font-medium flex items-center gap-1.5 whitespace-nowrap shrink-0 transition cursor-pointer"
              >
                <Sparkles className="w-3.5 h-3.5 text-indigo-300 shrink-0" />
                从设计稿拆图元
              </button>
            )}
            {!showForm && (
              <button
                onClick={openCreateForm}
                className="px-3.5 py-1.5 rounded-xl bg-gradient-to-r from-indigo-500 to-violet-500 hover:brightness-110 text-white text-xs font-medium flex items-center gap-1.5 whitespace-nowrap shrink-0 shadow-md shadow-indigo-500/20 transition cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5 shrink-0" />
                新建共享图元
              </button>
            )}
            <button
              onClick={onClose}
              className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-white/[0.07] transition cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        {showForm ? (
          <form onSubmit={handleSaveForm} className="flex-1 overflow-y-auto p-6">
            <div className="max-w-2xl mx-auto space-y-5">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">
                  {editing ? `编辑图元：${editing.name} (v${editing.version})` : '新建团队共享图元'}
                </h3>
                <button
                  type="button"
                  onClick={closeForm}
                  className="text-xs text-slate-400 hover:text-white cursor-pointer"
                >
                  返回图元列表
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div className="sm:col-span-2 space-y-1.5">
                  <label className="text-xs font-medium text-slate-300">图元名称 *</label>
                  <input
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    placeholder="例如：级联部门筛选器"
                    maxLength={80}
                    className="w-full px-3.5 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-slate-300">控件分类</label>
                  <select
                    value={formCategory}
                    onChange={(e) => setFormCategory(e.target.value)}
                    style={{ colorScheme: 'dark' }}
                    className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
                  >
                    {CATEGORIES.filter((c) => c !== '全部').map((c) => (
                      <option
                        key={c}
                        value={c}
                        className="bg-[#0e121d] text-slate-100"
                        style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}
                      >
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">图元定型（影响重建 HTML 时的嵌入方式）</label>
                <select
                  value={formElementKind}
                  onChange={(e) => setFormElementKind(e.target.value as '' | ElementKind)}
                  style={{ colorScheme: 'dark' }}
                  className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
                >
                  <option value="" className="bg-[#0e121d] text-slate-100" style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}>未定性 (按控件处理)</option>
                  <option value="control" className="bg-[#0e121d] text-slate-100" style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}>控件 (生成可交互 HTML)</option>
                  <option value="texture" className="bg-[#0e121d] text-slate-100" style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}>贴图 (原样嵌入图片资产)</option>
                </select>
              </div>

              {/* Image Upload Dropzone */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">控件示意图 (PNG / JPG) *</label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    if (f) handleFileUpload(f)
                  }}
                />
                <div
                  onClick={() => fileInputRef.current?.click()}
                  className="rounded-2xl border-2 border-dashed border-white/12 hover:border-indigo-400/50 bg-[#090c14]/80 p-5 flex flex-col items-center justify-center gap-3 cursor-pointer transition"
                >
                  {uploading ? (
                    <div className="flex items-center gap-2 text-xs text-indigo-300">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      正在计算 SHA-256 并存入不可变图元池...
                    </div>
                  ) : formPreviewUrl ? (
                    <div className="space-y-2 text-center">
                      <img
                        src={formPreviewUrl}
                        alt="preview"
                        className="max-h-44 rounded-xl border border-white/10 mx-auto object-contain bg-[#0e121d]"
                      />
                      <div className="text-[11px] font-mono text-slate-400">
                        SHA-256: {formHash.slice(0, 16)}...（点击重新上传）
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="w-10 h-10 rounded-xl bg-indigo-500/15 flex items-center justify-center">
                        <ImagePlus className="w-5 h-5 text-indigo-300" />
                      </div>
                      <div className="text-xs text-slate-300 flex items-center gap-1.5">
                        <Upload className="w-3.5 h-3.5" />
                        点击上传控件示意图（支持 PNG / JPG，最大 8MB）
                      </div>
                    </>
                  )}
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">
                  控件文字说明与交互规范 *
                </label>
                <textarea
                  value={formDesc}
                  onChange={(e) => setFormDesc(e.target.value)}
                  rows={4}
                  placeholder="详细描述控件的视觉结构、交互状态、联动反馈与业务规则，AI 将结合示意图与本段说明双轨理解..."
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-400 leading-relaxed"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-slate-400">长相 / 外观描述（可选）</label>
                  <input
                    value={formAppearance}
                    onChange={(e) => setFormAppearance(e.target.value)}
                    placeholder="视觉配色、边框圆角与结构..."
                    maxLength={600}
                    className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-slate-400">效果 / 交互补充（可选）</label>
                  <input
                    value={formEffect}
                    onChange={(e) => setFormEffect(e.target.value)}
                    placeholder="悬停高亮、点击反馈状态..."
                    maxLength={600}
                    className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-slate-400">交互触发方式（可选）</label>
                  <input
                    value={formInteraction}
                    onChange={(e) => setFormInteraction(e.target.value)}
                    placeholder="点击弹窗 / 输入过滤 / 拖拽..."
                    maxLength={600}
                    className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-slate-400">基础宽 px</label>
                    <input
                      type="number"
                      min={1}
                      max={4096}
                      value={formBaseWidth}
                      onChange={(e) => setFormBaseWidth(e.target.value)}
                      placeholder="如 320"
                      className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-slate-400">基础高 px</label>
                    <input
                      type="number"
                      min={1}
                      max={4096}
                      value={formBaseHeight}
                      onChange={(e) => setFormBaseHeight(e.target.value)}
                      placeholder="如 44"
                      className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
                    />
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-end gap-2.5 pt-2">
                <button
                  type="button"
                  onClick={closeForm}
                  className="px-4 py-2 rounded-xl text-xs text-slate-300 hover:bg-white/[0.06] cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={saving || uploading}
                  className="px-5 py-2 rounded-xl bg-indigo-500 hover:bg-indigo-400 disabled:opacity-40 text-white text-xs font-medium shadow-md shadow-indigo-500/20 cursor-pointer"
                >
                  {saving ? '保存中...' : editing ? '保存更新' : '发布图元'}
                </button>
              </div>
            </div>
          </form>
        ) : (
          <>
            {/* Filter & Search Bar */}
            <div className="px-6 py-3 border-b border-white/[0.06] bg-[#0b0e17] flex flex-wrap items-center justify-between gap-3 shrink-0">
              <div className="flex items-center gap-1.5 flex-wrap">
                {CATEGORIES.map((cat) => (
                  <button
                    key={cat}
                    onClick={() => setCategory(cat)}
                    className={`px-2.5 py-1 rounded-lg text-xs transition cursor-pointer ${
                      category === cat
                        ? 'bg-indigo-500/20 text-indigo-200 border border-indigo-400/35'
                        : 'text-slate-400 hover:text-slate-200 hover:bg-white/[0.05] border border-transparent'
                    }`}
                  >
                    {cat}
                  </button>
                ))}
              </div>

              <div className="relative w-60">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="搜索图元名称、说明、创建人..."
                  className="w-full pl-8 pr-3 py-1.5 rounded-xl bg-[#121625] border border-white/10 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-400"
                />
              </div>
            </div>

            {/* Grid */}
            <div className="flex-1 overflow-y-auto p-6">
              {loading ? (
                <div className="h-48 flex items-center justify-center gap-2 text-xs text-slate-400">
                  <Loader2 className="w-4 h-4 animate-spin text-indigo-400" />
                  正在加载共享图元库...
                </div>
              ) : elements.length === 0 ? (
                <div className="h-48 flex flex-col items-center justify-center gap-2 text-xs text-slate-500">
                  <Blocks className="w-6 h-6 text-slate-600" />
                  未找到匹配的共享图元
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  {elements.map((el) => {
                    const checked = selectedIds.includes(el.id)
                    return (
                      <div
                        key={el.id}
                        onClick={() => mode === 'pick' && toggleSelect(el.id)}
                        className={`group rounded-2xl border overflow-hidden flex flex-col transition ${
                          mode === 'pick' ? 'cursor-pointer' : ''
                        } ${
                          checked && mode === 'pick'
                            ? 'bg-indigo-500/12 border-indigo-400/60 ring-1 ring-indigo-400/40'
                            : 'bg-[#121625]/90 border-white/[0.08] hover:border-white/20'
                        }`}
                      >
                        <div
                          className="relative aspect-[16/10] bg-[#161b2a] overflow-hidden border-b border-white/[0.06] flex items-center justify-center p-2"
                          style={{
                            backgroundImage:
                              'linear-gradient(45deg, rgba(255,255,255,0.06) 25%, transparent 25%, transparent 75%, rgba(255,255,255,0.06) 75%), linear-gradient(45deg, rgba(255,255,255,0.06) 25%, transparent 25%, transparent 75%, rgba(255,255,255,0.06) 75%)',
                            backgroundSize: '14px 14px',
                            backgroundPosition: '0 0, 7px 7px',
                          }}
                        >
                          <img
                            src={`${el.image_url}?variant=thumb`}
                            alt={el.name}
                            loading="lazy"
                            className="w-full h-full object-contain group-hover:scale-[1.02] transition duration-300"
                          />
                          {/* Selection checkbox in pick mode */}
                          {mode === 'pick' && (
                            <div
                              className={`absolute top-2.5 left-2.5 w-5 h-5 rounded-md border flex items-center justify-center transition ${
                                checked
                                  ? 'bg-indigo-500 border-indigo-400 text-white'
                                  : 'bg-black/50 border-white/30 text-transparent'
                              }`}
                            >
                              <Check className="w-3.5 h-3.5" />
                            </div>
                          )}

                          <div className="absolute top-2.5 right-2.5 flex items-center gap-1.5">
                            {el.is_preset && (
                              <span className="text-[10px] px-2 py-0.5 rounded-full bg-cyan-500/20 border border-cyan-400/35 text-cyan-200 backdrop-blur-md flex items-center gap-1">
                                <Sparkles className="w-2.5 h-2.5" />
                                预置
                              </span>
                            )}
                            {(el.file_ext === 'svg' || el.image_url.toLowerCase().endsWith('.svg')) && (
                              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-md bg-emerald-500/20 border border-emerald-400/35 text-emerald-200 backdrop-blur-md">
                                SVG
                              </span>
                            )}
                            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-md bg-black/60 border border-white/15 text-slate-300">
                              v{el.version}
                            </span>
                          </div>
                        </div>

                        <div className="p-3.5 flex-1 flex flex-col justify-between gap-2.5">
                          <div className="space-y-1">
                            <div className="flex items-center justify-between gap-2">
                              <h4 className="text-sm font-medium text-white truncate">{el.name}</h4>
                              <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                                {el.can_edit ? (
                                  <select
                                    value={el.element_kind || ''}
                                    onChange={(e) =>
                                      handleQuickKindChange(el, e.target.value as '' | ElementKind)
                                    }
                                    title="图元定型（仅创建者可修改）"
                                    aria-label="图元定型"
                                    style={{ colorScheme: 'dark' }}
                                    className="text-[10px] px-1.5 py-0.5 rounded-md bg-white/[0.08] border border-white/15 text-slate-100 focus:outline-none cursor-pointer"
                                  >
                                    <option value="" className="bg-[#0e121d] text-slate-100" style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}>未定性</option>
                                    <option value="control" className="bg-[#0e121d] text-slate-100" style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}>控件</option>
                                    <option value="texture" className="bg-[#0e121d] text-slate-100" style={{ backgroundColor: '#0e121d', color: '#f1f5f9' }}>贴图</option>
                                  </select>
                                ) : (
                                  <span
                                    className={`text-[10px] px-1.5 py-0.5 rounded-md border ${
                                      el.element_kind === 'texture'
                                        ? 'bg-amber-500/15 border-amber-400/35 text-amber-200'
                                        : el.element_kind === 'control'
                                          ? 'bg-indigo-500/15 border-indigo-400/35 text-indigo-200'
                                          : 'bg-white/[0.05] border-white/10 text-slate-400'
                                    }`}
                                  >
                                    {el.element_kind === 'texture'
                                      ? '贴图'
                                      : el.element_kind === 'control'
                                        ? '控件'
                                        : '未定性'}
                                  </span>
                                )}
                                <span className="text-[10px] px-2 py-0.5 rounded-full bg-white/[0.06] text-slate-300 shrink-0">
                                  {el.category}
                                </span>
                              </div>
                            </div>
                            <p className="text-xs text-slate-400 line-clamp-3 leading-relaxed">
                              {el.description}
                            </p>
                          </div>

                          <div className="pt-2 border-t border-white/[0.06] flex items-center justify-between text-[11px] text-slate-500">
                            <span className="font-mono">
                              创建人: {el.creator_ldap}
                              {el.base_width && el.base_height ? ` · ${el.base_width}×${el.base_height}` : ''}
                            </span>
                            {el.can_edit && (
                              <div
                                className="flex items-center gap-1"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <button
                                  onClick={() => openEditForm(el)}
                                  className="px-2 py-0.5 rounded-md hover:bg-white/10 text-slate-300 hover:text-white flex items-center gap-1 cursor-pointer"
                                >
                                  <Pencil className="w-3 h-3" />
                                  编辑
                                </button>
                                <button
                                  onClick={() => handleDelete(el)}
                                  className="px-2 py-0.5 rounded-md hover:bg-rose-500/15 text-slate-400 hover:text-rose-300 flex items-center gap-1 cursor-pointer"
                                >
                                  <Trash2 className="w-3 h-3" />
                                  删除
                                </button>
                              </div>
                            )}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>

            {/* Footer */}
            <div className="px-6 py-3.5 border-t border-white/[0.08] bg-[#0b0e17] flex items-center justify-between shrink-0">
              <div className="text-xs text-slate-400">
                {mode === 'pick' ? (
                  <>
                    已选择 <span className="font-mono text-indigo-300 font-semibold">{selectedIds.length}</span> 个图元（发送时后端将快照至 <code className="text-[11px] text-slate-300">.context/elements/</code> 双轨喂给 AI）
                  </>
                ) : (
                  <>共 {elements.length} 个团队共享图元 · 支持全员复用</>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={onClose}
                  className="px-4 py-2 rounded-xl text-xs text-slate-300 hover:bg-white/[0.06] whitespace-nowrap transition cursor-pointer"
                >
                  {mode === 'pick' ? '取消' : '关闭'}
                </button>
                {mode === 'pick' && (
                  <button
                    onClick={handleConfirm}
                    className="px-4 py-2 rounded-xl bg-gradient-to-r from-indigo-500 to-violet-500 hover:brightness-110 text-white text-xs font-medium whitespace-nowrap shadow-md shadow-indigo-500/20 transition cursor-pointer"
                  >
                    确定导入 ({selectedIds.length})
                  </button>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
