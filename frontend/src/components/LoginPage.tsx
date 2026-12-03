import React, { useState } from 'react'
import { motion } from 'framer-motion'
import {
  ArrowRight,
  Blocks,
  CheckCircle2,
  Eye,
  Layers,
  Lock,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  User,
} from 'lucide-react'
import { api } from '../api'
import type { UserInfo } from '../types'

interface LoginPageProps {
  onSuccess: (user: UserInfo) => void
}

const DEMO_ACCOUNTS = [
  { username: 'zhangsan', password: '123456', role: '产品经理' },
  { username: 'lisi', password: '123456', role: '交互设计师' },
  { username: 'wangwu', password: '123456', role: '前端架构师' },
  { username: 'admin', password: 'admin123', role: '平台管理员' },
]

export const LoginPage: React.FC<LoginPageProps> = ({ onSuccess }) => {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!username.trim() || !password) {
      setError('请输入公司 LDAP 域账号与密码')
      return
    }
    setLoading(true)
    setError(null)
    try {
      const user = await api.login(username.trim(), password)
      onSuccess(user)
    } catch (err) {
      setError(err instanceof Error ? err.message : '登录失败，请核对域账号与密码')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="obsidian-mesh min-h-screen w-screen flex items-center justify-center p-6 lg:p-10 relative overflow-hidden">
      {/* Subtle architectural grid lines */}
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-transparent via-transparent to-[#07090e]/90" />

      <div className="relative z-10 w-full max-w-6xl grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center">
        {/* Left Editorial Showcase */}
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.55 }}
          className="lg:col-span-7 space-y-8"
        >
          <div className="inline-flex items-center gap-2.5 px-3.5 py-1.5 rounded-full border border-indigo-400/25 bg-indigo-500/10 text-indigo-300 text-xs font-medium tracking-wide">
            <span className="w-2 h-2 rounded-full bg-cyan-400 animate-pulse" />
            内网 AI 交互原型工程工作台 · Phase 1 MVP v1.0
          </div>

          <div className="space-y-4">
            <h1 className="text-4xl lg:text-5xl font-semibold tracking-tight text-white leading-[1.15]">
              把文字需求与团队图元，
              <br />
              <span className="bg-gradient-to-r from-indigo-300 via-cyan-200 to-indigo-400 bg-clip-text text-transparent">
                瞬间锻造为可点击交互原型
              </span>
            </h1>
            <p className="text-slate-400 text-base lg:text-lg max-w-xl leading-relaxed">
              打开浏览器用公司 LDAP 账号直登，免配本机环境与密钥。服务端 Harness 白名单沙箱生成、实时 Trace 透明可见、改崩自动还原上一版，一键导出纯离线交互 Demo。
            </p>
          </div>

          {/* Stylized live workbench preview card */}
          <div className="rounded-2xl border border-white/10 bg-[#0e121d]/90 p-4 shadow-2xl shadow-indigo-950/40 backdrop-blur-xl">
            <div className="flex items-center justify-between pb-3 mb-3 border-b border-white/[0.07]">
              <div className="flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full bg-rose-500/80" />
                <span className="w-2.5 h-2.5 rounded-full bg-amber-400/80" />
                <span className="w-2.5 h-2.5 rounded-full bg-emerald-400/80" />
                <span className="ml-2 text-xs text-slate-400 font-mono">ProtoForge Studio · V2 实时预览</span>
              </div>
              <div className="flex items-center gap-2 text-[11px] text-emerald-300 bg-emerald-500/10 border border-emerald-500/20 px-2.5 py-0.5 rounded-full">
                <ShieldCheck className="w-3.5 h-3.5" />
                零外链离线校验通过
              </div>
            </div>
            <div className="grid grid-cols-12 gap-3">
              {/* Mock mini canvas */}
              <div className="col-span-7 rounded-xl bg-[#090c14] border border-white/[0.06] p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="h-2.5 w-24 rounded bg-indigo-400/50" />
                  <div className="flex gap-1.5">
                    <div className="h-5 w-12 rounded-md bg-white/5 border border-white/10" />
                    <div className="h-5 w-14 rounded-md bg-indigo-500/80" />
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  {[
                    { label: '待审批', val: '18', col: 'text-indigo-300' },
                    { label: '通过率', val: '96.4%', col: 'text-emerald-300' },
                    { label: '平均耗时', val: '1.8h', col: 'text-cyan-300' },
                  ].map((item) => (
                    <div
                      key={item.label}
                      className="rounded-lg bg-white/[0.03] border border-white/[0.06] p-2"
                    >
                      <div className="text-[10px] text-slate-500">{item.label}</div>
                      <div className={`text-sm font-semibold tabular-nums mt-0.5 ${item.col}`}>
                        {item.val}
                      </div>
                    </div>
                  ))}
                </div>
                <div className="space-y-1.5 pt-1">
                  <div className="h-6 rounded-md bg-white/[0.04] border border-white/[0.05] flex items-center px-2 justify-between">
                    <div className="h-1.5 w-24 rounded bg-slate-500/60" />
                    <div className="h-3 w-10 rounded-full bg-emerald-500/25 border border-emerald-400/30" />
                  </div>
                  <div className="h-6 rounded-md bg-white/[0.04] border border-white/[0.05] flex items-center px-2 justify-between">
                    <div className="h-1.5 w-28 rounded bg-slate-500/60" />
                    <div className="h-3 w-10 rounded-full bg-amber-500/25 border border-amber-400/30" />
                  </div>
                </div>
              </div>
              {/* Mock mini Trace stream */}
              <div className="col-span-5 space-y-2">
                {[
                  { icon: Sparkles, label: '思考与布局规划', time: '0.8s', tone: 'text-violet-300 border-violet-500/20 bg-violet-500/10' },
                  { icon: Eye, label: '读取 2 个共享图元', time: '0.1s', tone: 'text-sky-300 border-sky-500/20 bg-sky-500/10' },
                  { icon: Layers, label: '编写 index.html', time: '3.4s', tone: 'text-indigo-300 border-indigo-500/20 bg-indigo-500/10' },
                  { icon: CheckCircle2, label: '原子落盘 V2 快照', time: '0.1s', tone: 'text-emerald-300 border-emerald-500/20 bg-emerald-500/10' },
                ].map((t) => {
                  const Icon = t.icon
                  return (
                    <div
                      key={t.label}
                      className={`rounded-lg border px-2.5 py-1.5 flex items-center justify-between text-[11px] ${t.tone}`}
                    >
                      <span className="flex items-center gap-1.5 truncate">
                        <Icon className="w-3.5 h-3.5 shrink-0" />
                        <span className="truncate">{t.label}</span>
                      </span>
                      <span className="font-mono text-[10px] opacity-80 ml-1 tabular-nums">{t.time}</span>
                    </div>
                  )
                })}
              </div>
            </div>
          </div>

          {/* 3 feature highlights */}
          <div className="grid grid-cols-3 gap-4 pt-1">
            {[
              { icon: ShieldCheck, title: '内网安全沙箱', desc: '仅开放文件读写白名单，禁 Bash 与外链' },
              { icon: Blocks, title: '全员共享图元', desc: '图片 Hash 不可变存储，双轨喂给多模态 AI' },
              { icon: RotateCcw, title: '线性版本兜底', desc: '改崩 / 超时自动还原上一版，刷新不丢进度' },
            ].map((f) => {
              const Icon = f.icon
              return (
                <div key={f.title} className="space-y-1">
                  <div className="flex items-center gap-1.5 text-slate-200 text-sm font-medium">
                    <Icon className="w-4 h-4 text-indigo-400" />
                    {f.title}
                  </div>
                  <p className="text-xs text-slate-400 leading-relaxed">{f.desc}</p>
                </div>
              )
            })}
          </div>
        </motion.div>

        {/* Right LDAP Login Card */}
        <motion.div
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.55, delay: 0.08 }}
          className="lg:col-span-5"
        >
          <div className="glass-surface rounded-2xl border border-white/10 p-7 lg:p-8 shadow-2xl shadow-black/60">
            <div className="flex items-center gap-3 mb-7">
              <div className="w-11 h-11 rounded-xl bg-gradient-to-br from-indigo-500 via-violet-500 to-cyan-400 flex items-center justify-center shadow-lg shadow-indigo-500/25">
                <Sparkles className="w-5 h-5 text-white" />
              </div>
              <div>
                <h2 className="text-lg font-semibold text-white tracking-tight">ProtoForge 工作台</h2>
                <p className="text-xs text-slate-400">使用公司 LDAP 域账号直接登录</p>
              </div>
            </div>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">公司 LDAP 域账号</label>
                <div className="relative">
                  <User className="w-4 h-4 text-slate-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="例如：zhangsan"
                    autoComplete="username"
                    className="w-full pl-10 pr-4 py-2.5 rounded-xl bg-[#0a0d16] border border-white/10 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-400/70 focus:ring-2 focus:ring-indigo-500/20 transition"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">域账号密码</label>
                <div className="relative">
                  <Lock className="w-4 h-4 text-slate-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="请输入域账号密码"
                    autoComplete="current-password"
                    className="w-full pl-10 pr-4 py-2.5 rounded-xl bg-[#0a0d16] border border-white/10 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-400/70 focus:ring-2 focus:ring-indigo-500/20 transition"
                  />
                </div>
              </div>

              {error && (
                <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 px-3.5 py-2.5 text-xs text-rose-200">
                  {error}
                </div>
              )}

              <button
                type="submit"
                disabled={loading}
                className="w-full py-2.5 px-4 rounded-xl bg-gradient-to-r from-indigo-500 via-violet-500 to-indigo-600 hover:from-indigo-400 hover:to-violet-500 text-white text-sm font-medium shadow-lg shadow-indigo-500/25 transition flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer"
              >
                {loading ? '正在通过 LDAP 鉴权...' : '登录进入个人空间'}
                <ArrowRight className="w-4 h-4" />
              </button>
            </form>

            {/* Quick-fill demo LDAP accounts for seed testing */}
            <div className="mt-6 pt-5 border-t border-white/[0.07]">
              <div className="flex items-center justify-between mb-2.5">
                <span className="text-[11px] font-medium text-slate-400">内网演示 / 种子测试域账号（点击快填）</span>
                <span className="text-[10px] font-mono text-slate-500">Mock LDAP Ready</span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                {DEMO_ACCOUNTS.map((acc) => (
                  <button
                    key={acc.username}
                    type="button"
                    onClick={() => {
                      setUsername(acc.username)
                      setPassword(acc.password)
                      setError(null)
                    }}
                    className="text-left px-3 py-2 rounded-lg bg-white/[0.03] hover:bg-indigo-500/15 border border-white/[0.07] hover:border-indigo-400/35 transition cursor-pointer group"
                  >
                    <div className="text-xs font-mono text-slate-200 group-hover:text-indigo-200">
                      {acc.username}
                    </div>
                    <div className="text-[10px] text-slate-500">{acc.role}</div>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </motion.div>
      </div>
    </div>
  )
}
