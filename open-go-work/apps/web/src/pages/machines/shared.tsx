/** 机器页共享层(desktop/mobile 同源,只分皮):数据 hooks、签发令牌对话框、
 *  详情面板(评估/模型来源/改名/项目/吊销)。两版 UI 只做布局,禁止复制逻辑。 */
import { useCallback, useEffect, useState } from "react"
import { Check, Copy, Loader2, RefreshCw, Server, X } from "lucide-react"
import { NeedKeyError } from "@/lib/api"
import {
  ENROLL_TOKEN_NOTE,
  INSTALL_HINT,
  KIND_LABEL,
  MODEL_SOURCE_HINT,
  MODEL_SOURCE_LABEL,
  buildEnrollCommand,
  formatRelative,
  gradeItem,
  isValidMachineName,
  machineSubline,
  sortAssessmentItems,
  stateBadge,
  verdictBadge,
  type Badge,
  type EnrollLabel,
  type Machine,
  type MachineDetail,
  type ModelSource,
  type Tone,
} from "@/lib/machines"
import {
  assessMachine,
  fetchMachine,
  fetchMachines,
  issueEnrollToken,
  patchMachine,
  revokeMachine,
  type EnrollToken,
} from "@/lib/machinesApi"
import { cn } from "@/lib/utils"
import { GradeChip } from "./GradeChip"
import { OneClickEnroll } from "./OneClickEnroll"

/** 列表轮询间隔:心跳 30s 一次,5s 足够让「失联」及时翻出来。 */
const LIST_POLL_MS = 5000
/** 相对时间的重绘节拍:秒级精度要求每秒刷新。 */
const NOW_TICK_MS = 1000
/** 复制成功提示停留时长。 */
const COPIED_FLASH_MS = 1500

export interface MachinesPageProps {
  /** 页面当前是否可见(保活渲染下隐藏时停轮询) */
  active: boolean
}

function errorText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback
}

export function useNow(active: boolean): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    if (!active) return
    const id = window.setInterval(() => setNow(new Date()), NOW_TICK_MS)
    return () => window.clearInterval(id)
  }, [active])
  return now
}

/** 机器列表:进入即拉,可见期间轮询;401 交给全局 KeyGate(吞掉由其接管)。 */
export function useMachines(active: boolean) {
  const [machines, setMachines] = useState<Machine[] | null>(null)
  const [err, setErr] = useState("")

  const reload = useCallback(async () => {
    try {
      setMachines(await fetchMachines())
      setErr("")
    } catch (e) {
      if (e instanceof NeedKeyError) return
      setErr(errorText(e, "机器列表拉取失败"))
    }
  }, [])

  useEffect(() => {
    if (!active) return
    void reload()
    const id = window.setInterval(() => void reload(), LIST_POLL_MS)
    return () => window.clearInterval(id)
  }, [active, reload])

  return { machines, err, reload }
}

/** 详情与动作:复检/改名/改标签/改模型来源/吊销;结果回执走 msg。 */
export function useMachineDetail(machineId: string | null, onChanged: () => void) {
  const [detail, setDetail] = useState<MachineDetail | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")

  const load = useCallback(async () => {
    if (machineId == null) return setDetail(null)
    try {
      setDetail(await fetchMachine(machineId))
    } catch (e) {
      if (e instanceof NeedKeyError) return
      setMsg(errorText(e, "详情拉取失败"))
    }
  }, [machineId])

  useEffect(() => {
    setDetail(null)
    setMsg("")
    void load()
  }, [load])

  const run = useCallback(
    async (action: () => Promise<unknown>, okMsg: string) => {
      setBusy(true)
      setMsg("")
      try {
        await action()
        setMsg(okMsg)
        await load()
        onChanged()
      } catch (e) {
        if (e instanceof NeedKeyError) return
        setMsg(errorText(e, "操作失败"))
      } finally {
        setBusy(false)
      }
    },
    [load, onChanged],
  )

  return {
    detail,
    busy,
    msg,
    reassess: () => machineId != null && run(() => assessMachine(machineId), "复检完成"),
    rename: (name: string) => machineId != null && run(() => patchMachine(machineId, { name }), "已改名"),
    relabel: (label: EnrollLabel) =>
      machineId != null && run(() => patchMachine(machineId, { label }), "标签已更新"),
    setModelSource: (source: ModelSource) =>
      machineId != null && run(() => patchMachine(machineId, { model_source: source }), "模型来源已切换"),
    revoke: () => machineId != null && run(() => revokeMachine(machineId), "已吊销"),
  }
}

// ------------------------------------------------------------------ 小部件

const TONE_CLASS: Record<Tone, string> = {
  ok: "bg-primary/15 text-grow-ink",
  warn: "bg-accent/20 text-accent-foreground",
  bad: "bg-destructive/10 text-destructive",
  muted: "bg-muted text-muted-foreground",
}

const TONE_DOT: Record<Tone, string> = {
  ok: "bg-grow",
  warn: "bg-accent",
  bad: "bg-destructive",
  muted: "bg-muted-foreground/40",
}

export function ToneBadge({ badge, className }: { badge: Badge; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium",
        TONE_CLASS[badge.tone],
        className,
      )}
    >
      <span className={cn("size-1.5 rounded-full", TONE_DOT[badge.tone])} />
      {badge.label}
    </span>
  )
}

export function KindTag({ kind }: { kind: Machine["kind"] }) {
  return (
    <span className="shrink-0 rounded-sm border border-border px-1.5 py-px text-[10px] text-muted-foreground">
      {KIND_LABEL[kind]}
    </span>
  )
}

// 副标题规则在 lib/machines.ts(纯函数,有单测);Desktop/Mobile 仍从这里取
export { machineSubline }

export function heartbeatText(m: Machine, now: Date): string {
  return m.kind === "server" ? "控制面进程内" : formatRelative(m.last_heartbeat_at, now)
}

export function machineBadges(m: Machine): { state: Badge; verdict: Badge | null } {
  return {
    state: stateBadge(m),
    verdict: m.kind === "server" ? null : verdictBadge(m.latest_verdict),
  }
}

// ------------------------------------------------------------------ 接入对话框

type EnrollPhase = { kind: "form" } | { kind: "issued"; token: EnrollToken; name: string; label: EnrollLabel }

function CopyBlock({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), COPIED_FLASH_MS)
    } catch {
      // 非安全上下文拿不到剪贴板:提示手动选中,不吞错
      window.alert("浏览器禁止自动复制,请手动选中命令复制")
    }
  }
  return (
    <div className="relative rounded-md bg-muted/70">
      <pre className="whitespace-pre-wrap break-all px-3 py-2.5 pr-10 font-mono text-[11.5px] leading-relaxed">{text}</pre>
      <button
        type="button"
        aria-label="复制命令"
        onClick={() => void copy()}
        className="absolute right-1.5 top-1.5 rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-background hover:text-foreground"
      >
        {copied ? <Check className="size-3.5 text-grow-ink" /> : <Copy className="size-3.5" />}
      </button>
    </div>
  )
}

type EnrollMode = "oneclick" | "manual"

export function EnrollDialog({
  open,
  onClose,
  onIssued,
  onViewMachine,
}: {
  open: boolean
  onClose: () => void
  onIssued: () => void
  onViewMachine: (machineId: string) => void
}) {
  const [mode, setMode] = useState<EnrollMode>("oneclick")
  const [name, setName] = useState("")
  const [label, setLabel] = useState<EnrollLabel>("local")
  const [phase, setPhase] = useState<EnrollPhase>({ kind: "form" })
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")

  useEffect(() => {
    if (open) return
    setMode("oneclick")
    setName("")
    setLabel("local")
    setPhase({ kind: "form" })
    setMsg("")
  }, [open])

  if (!open) return null

  async function issue() {
    const trimmed = name.trim()
    if (!isValidMachineName(trimmed)) {
      setMsg("名称只能用字母、数字、点、下划线、短横线(1-64 位)")
      return
    }
    setBusy(true)
    setMsg("")
    try {
      const token = await issueEnrollToken(trimmed)
      setPhase({ kind: "issued", token, name: trimmed, label })
      onIssued()
    } catch (e) {
      setMsg(errorText(e, "签发失败"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-3 backdrop-blur-[2px] sm:items-center sm:p-6"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label="接入新机器"
        className="max-h-[88dvh] w-full max-w-lg overflow-y-auto rounded-xl border border-border bg-card shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 pb-3 pt-4">
          <h2 className="text-[15px] font-semibold">接入新机器</h2>
          <button
            aria-label="关闭"
            onClick={onClose}
            className="rounded-full p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="mx-5 mb-3 grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
          {(["oneclick", "manual"] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setMode(key)}
              className={cn(
                "rounded-md py-1.5 text-[13px] transition-colors",
                mode === key ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {key === "oneclick" ? "一键接入(SSH)" : "手动接入"}
            </button>
          ))}
        </div>

        {mode === "oneclick" ? (
          <OneClickEnroll onFinished={onIssued} onViewMachine={onViewMachine} onClose={onClose} />
        ) : phase.kind === "form" ? (
          <div className="space-y-3.5 px-5 pb-5">
            <label className="block space-y-1.5 text-xs text-muted-foreground">
              机器名称
              <input
                className="h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[13px] text-foreground outline-none focus:border-primary/50"
                placeholder="如 mac-studio"
                value={name}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && !busy && void issue()}
              />
            </label>
            <fieldset className="space-y-1.5">
              <legend className="text-xs text-muted-foreground">机器类别</legend>
              <div className="grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
                {(["local", "remote"] as const).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setLabel(key)}
                    className={cn(
                      "rounded-md py-1.5 text-[13px] transition-colors",
                      label === key ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {KIND_LABEL[key]}
                  </button>
                ))}
              </div>
              <p className="text-[11px] text-muted-foreground">
                本机 = 和你同一网络的个人电脑;远端 = 云主机或他人托管的机器。仅作标签,可事后修改。
              </p>
            </fieldset>
            {msg && <p className="text-[11px] text-destructive">{msg}</p>}
            <div className="flex justify-end pt-1">
              <button
                onClick={() => void issue()}
                disabled={busy}
                className="flex h-9 items-center gap-1.5 rounded-md bg-primary px-4 text-[13px] font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                {busy && <Loader2 className="size-3.5 animate-spin" />}
                签发启动令牌
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-3 px-5 pb-5">
            <p className="text-[13px] text-foreground/85">{INSTALL_HINT}</p>
            <CopyBlock
              text={buildEnrollCommand({
                serverOrigin: window.location.origin,
                token: phase.token.token,
                name: phase.name,
                label: phase.label,
              })}
            />
            <p className="rounded-md bg-accent/15 px-2.5 py-2 text-[12px] text-accent-foreground">{ENROLL_TOKEN_NOTE}</p>
            <div className="flex justify-end pt-1">
              <button
                onClick={onClose}
                className="h-9 rounded-md border border-border px-4 text-[13px] transition-colors hover:bg-muted"
              >
                完成
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ 详情面板

const SERVER_READONLY_NOTE = "项目在控制面进程内执行,无需接入、评估与吊销。此处只读。"

export function MachineDetailPanel({
  machineId,
  now,
  onChanged,
}: {
  machineId: string
  now: Date
  onChanged: () => void
}) {
  const d = useMachineDetail(machineId, onChanged)
  const [nameDraft, setNameDraft] = useState("")
  const [renaming, setRenaming] = useState(false)
  const [confirmRevoke, setConfirmRevoke] = useState(false)

  useEffect(() => {
    setRenaming(false)
    setConfirmRevoke(false)
  }, [machineId])

  const m = d.detail
  if (m == null) {
    return <p className="py-10 text-center text-[13px] text-muted-foreground">{d.msg || "加载中…"}</p>
  }
  const isServer = m.kind === "server"
  const revoked = m.availability === "unassigned"
  const items = m.assessment ? sortAssessmentItems(m.assessment.items) : []

  async function submitRename() {
    const next = nameDraft.trim()
    if (!isValidMachineName(next)) return
    await d.rename(next)
    setRenaming(false)
  }

  return (
    <div className="space-y-6">
      <section>
        <div className="flex flex-wrap items-center gap-2">
          <Server className="size-4 text-muted-foreground" strokeWidth={1.75} />
          {renaming ? (
            <span className="flex items-center gap-1.5">
              <input
                autoFocus
                className="h-8 w-44 rounded-md border border-input bg-background px-2 font-mono text-[13px] outline-none focus:border-primary/50"
                value={nameDraft}
                onChange={(e) => setNameDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void submitRename()
                  if (e.key === "Escape") setRenaming(false)
                }}
              />
              <button
                disabled={d.busy || !isValidMachineName(nameDraft.trim())}
                onClick={() => void submitRename()}
                className="h-8 rounded-md border border-border px-2.5 text-xs transition-colors hover:bg-muted disabled:opacity-50"
              >
                保存
              </button>
            </span>
          ) : (
            <h2 className="text-lg font-semibold">{m.name}</h2>
          )}
          <KindTag kind={m.kind} />
          <ToneBadge badge={stateBadge(m)} />
          {!isServer && !renaming && !revoked && (
            <button
              className="ml-auto text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
              onClick={() => {
                setNameDraft(m.name)
                setRenaming(true)
              }}
            >
              改名
            </button>
          )}
        </div>
        <p className="mt-1 text-[12px] text-muted-foreground">
          {isServer
            ? SERVER_READONLY_NOTE
            : [machineSubline(m), `最后心跳 ${heartbeatText(m, now)}`].filter(Boolean).join(" · ")}
        </p>
        {m.reason && !isServer && <p className="mt-1.5 text-[12px] text-accent-foreground">{m.reason}</p>}
        {d.msg && <p className="mt-1.5 break-all text-[12px] text-muted-foreground">{d.msg}</p>}
      </section>

      {!isServer && (
        <section className="space-y-2">
          <h3 className="text-[13px] font-medium text-muted-foreground">类别标签</h3>
          <div className="inline-grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
            {(["local", "remote"] as const).map((key) => (
              <button
                key={key}
                disabled={d.busy || revoked}
                onClick={() => m.kind !== key && void d.relabel(key)}
                className={cn(
                  "rounded-md px-4 py-1 text-[13px] transition-colors disabled:opacity-60",
                  m.kind === key ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {KIND_LABEL[key]}
              </button>
            ))}
          </div>
        </section>
      )}

      {!isServer && (
        <section className="space-y-2">
          <h3 className="text-[13px] font-medium text-muted-foreground">模型来源</h3>
          <div className="space-y-1">
            {(Object.keys(MODEL_SOURCE_LABEL) as ModelSource[]).map((source) => (
              <label
                key={source}
                className={cn(
                  "flex cursor-pointer items-start gap-2.5 rounded-lg px-2.5 py-2 transition-colors",
                  m.model_source === source ? "bg-primary/10" : "hover:bg-muted/60",
                )}
              >
                <input
                  type="radio"
                  name={`model-source-${m.id}`}
                  className="mt-1 accent-[var(--primary)]"
                  checked={m.model_source === source}
                  disabled={d.busy || revoked}
                  onChange={() => void d.setModelSource(source)}
                />
                <span className="min-w-0">
                  <span className="block text-[13px] font-medium">{MODEL_SOURCE_LABEL[source]}</span>
                  <span className="block text-[11.5px] leading-relaxed text-muted-foreground">
                    {MODEL_SOURCE_HINT[source]}
                  </span>
                </span>
              </label>
            ))}
          </div>
        </section>
      )}

      {!isServer && (
        <section className="space-y-2">
          <div className="flex items-center gap-2">
            <h3 className="text-[13px] font-medium text-muted-foreground">接管评估</h3>
            <ToneBadge badge={verdictBadge(m.assessment?.verdict ?? m.latest_verdict)} />
            {m.assessment?.checked_at && (
              <span className="text-[11px] text-muted-foreground">{formatRelative(m.assessment.checked_at, now)}</span>
            )}
            <button
              disabled={d.busy || revoked || !m.online}
              onClick={() => void d.reassess()}
              title={m.online ? "立即复检" : "机器离线,无法复检"}
              className="ml-auto flex h-7 items-center gap-1 rounded-md border border-border px-2 text-xs transition-colors hover:bg-muted disabled:opacity-50"
            >
              {d.busy ? <Loader2 className="size-3 animate-spin" /> : <RefreshCw className="size-3" />}
              立即复检
            </button>
          </div>
          {items.length === 0 ? (
            <p className="rounded-lg border border-dashed border-border px-4 py-5 text-center text-xs text-muted-foreground">
              还没有评估结果
            </p>
          ) : (
            <ul className="divide-y divide-border">
              {items.map((item) => (
                <li key={item.id} className="flex items-start gap-2.5 py-2">
                  <GradeChip grade={gradeItem(item)} />
                  <div className="min-w-0 flex-1">
                    <div className="break-words text-[13px]">
                      <span className="font-mono text-[12px]">{item.id}</span>
                      <span className="ml-2 text-muted-foreground">{item.detail}</span>
                    </div>
                    {!item.ok && item.fix && (
                      <p className="mt-0.5 break-words text-[12px] text-accent-foreground">修复建议:{item.fix}</p>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <section className="space-y-2">
        <h3 className="text-[13px] font-medium text-muted-foreground">项目({m.projects.length})</h3>
        {m.projects.length === 0 ? (
          <p className="text-xs text-muted-foreground">该机器上还没有项目</p>
        ) : (
          <ul className="flex flex-wrap gap-1.5">
            {m.projects.map((p) => (
              <li key={p.id} className="rounded-full bg-muted px-2.5 py-1 text-[12px]">
                {p.name}
              </li>
            ))}
          </ul>
        )}
      </section>

      {!isServer && !revoked && (
        <section className="border-t border-dashed border-border pt-4">
          {confirmRevoke ? (
            <div className="space-y-2 rounded-lg bg-destructive/10 p-3">
              <p className="text-[12.5px] text-destructive">
                吊销后该机器立即断开且不可恢复,其上的 {m.projects.length} 个项目变为只读,需重新指定机器。确认吊销?
              </p>
              <div className="flex gap-2">
                <button
                  disabled={d.busy}
                  onClick={() => void d.revoke()}
                  className="h-8 rounded-md bg-destructive px-3 text-xs font-medium text-destructive-foreground disabled:opacity-50"
                >
                  确认吊销
                </button>
                <button
                  onClick={() => setConfirmRevoke(false)}
                  className="h-8 rounded-md border border-border px-3 text-xs transition-colors hover:bg-muted"
                >
                  取消
                </button>
              </div>
            </div>
          ) : (
            <button
              onClick={() => setConfirmRevoke(true)}
              className="h-8 rounded-md border border-destructive/40 px-3 text-xs text-destructive transition-colors hover:bg-destructive/10"
            >
              吊销机器
            </button>
          )}
        </section>
      )}
    </div>
  )
}
