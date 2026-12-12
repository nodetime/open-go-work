/** 机器页共享层(desktop/mobile 同源,只分皮):数据 hooks、接入对话框入口、
 *  详情面板(评估/模型来源/改名/项目/吊销)。两版 UI 只做布局,禁止复制逻辑。 */
import { onHubChange } from "@/hooks/useHubSocket"
import { lazy, Suspense, useCallback, useEffect, useState } from "react"
import { ArrowUpCircle, Loader2, RefreshCw, Server, TerminalSquare } from "lucide-react"
import { NeedKeyError } from "@/lib/api"
import {
  KIND_LABEL,
  MODEL_SOURCE_HINT,
  MODEL_SOURCE_LABEL,
  formatRelative,
  gradeItem,
  isValidMachineName,
  machineSubline,
  memoryAlertBadge,
  memorySummary,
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
  patchMachine,
  revokeMachine,
  fetchClaudeInfo,
  fetchClaudeLatest,
  upgradeClaudeStream,
  type ClaudeInfo,
} from "@/lib/machinesApi"
import { cn } from "@/lib/utils"
import { GradeChip } from "./GradeChip"
import { TagEditor } from "./TagChips"

/** 列表轮询间隔:心跳 30s 一次,5s 足够让「失联」及时翻出来。 */
// 兜底对账:上下线靠 /ws/hub 推送即时刷新,轮询只防推送丢失
const LIST_POLL_MS = 30000
/** 相对时间的重绘节拍:秒级精度要求每秒刷新。 */
const NOW_TICK_MS = 1000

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
    const offHub = onHubChange(() => void reload())
    return () => {
      window.clearInterval(id)
      offHub()
    }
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
    reload: async () => {
      await load()
      onChanged()
    },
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

const MEMORY_BAR_CLASS: Record<string, string> = {
  ok: "bg-grow",
  warn: "bg-accent",
  critical: "bg-destructive",
  unknown: "bg-muted-foreground/40",
}

/** 详情页内存条:占比条 + 已用/总量 + 节点进程自身占用。 */
export function MemoryMeter({ m }: { m: Machine }) {
  const summary = memorySummary(m)
  if (!summary) return null
  const percent = m.memory?.used_percent ?? 0
  return (
    <div className="mt-2.5" aria-label="内存占用">
      <div className="flex items-baseline justify-between text-[12px]">
        <span className="text-muted-foreground">内存</span>
        <span className="tabular-nums">
          {summary.text}
          {summary.rss && <span className="ml-2 text-muted-foreground">{summary.rss}</span>}
        </span>
      </div>
      {m.memory && (
        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted">
          <div
            className={cn("h-full rounded-full transition-[width]", MEMORY_BAR_CLASS[summary.level])}
            style={{ width: `${Math.min(percent, 100)}%` }}
          />
        </div>
      )}
    </div>
  )
}

/** 列表行内存告警徽标(吃紧才出现)。 */
export function MemoryAlert({ m }: { m: Machine }) {
  const badge = memoryAlertBadge(m)
  return badge ? <ToneBadge badge={badge} /> : null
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

// 对话框本体在 EnrollDialog.tsx(Desktop/Mobile 直接引用)

// ------------------------------------------------------------------ 详情面板

const SERVER_READONLY_NOTE = "项目在控制面进程内执行,无需接入、评估与吊销。此处只读。"

const TerminalView = lazy(() =>
  import("@/components/TerminalView").then((mod) => ({ default: mod.TerminalView })),
)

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
  const [terminalOpen, setTerminalOpen] = useState(false)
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
        <MemoryMeter m={m} />
        {!isServer && !revoked && (
          <button
            disabled={!m.online}
            onClick={() => setTerminalOpen(true)}
            title={m.online ? "在该机器上打开终端(起始目录为其第一个工作目录)" : "机器离线,无法打开终端"}
            className="mt-2.5 flex h-7 items-center gap-1 rounded-md border border-border px-2 text-xs transition-colors hover:bg-muted disabled:opacity-50"
          >
            <TerminalSquare className="size-3" />
            打开终端
          </button>
        )}
        {terminalOpen && (
          <Suspense fallback={null}>
            <TerminalView
              target={{ kind: "machine", id: m.id }}
              machineName={m.name}
              onExit={() => setTerminalOpen(false)}
            />
          </Suspense>
        )}
        {!isServer && <ClaudeUpgradeRow machine={m} onDone={() => void d.reload()} />}
        {m.reason && !isServer && <p className="mt-1.5 text-[12px] text-accent-foreground">{m.reason}</p>}
        {d.msg && <p className="mt-1.5 break-all text-[12px] text-muted-foreground">{d.msg}</p>}
      </section>

      <TagEditor
        machineId={m.id}
        tags={m.tags ?? []}
        systemTags={m.system_tags ?? []}
        readOnly={revoked}
        onChanged={() => void d.reload()}
      />

      {!isServer && (
        <section className="space-y-2">
          <h3 className="text-[13px] font-medium text-muted-foreground">机器类别</h3>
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


/** 节点上 Claude Code 的一行:是哪一个、什么版本、装在哪,以及安装/升级入口。
 *  查找与安装都在节点上做(规则与会话启动一致);这里只读状态、跟随进度。 */
function ClaudeUpgradeRow({
  machine,
  onDone,
}: {
  machine: Machine
  onDone: () => void
}) {
  const [latest, setLatest] = useState<string | null>(null)
  const [info, setInfo] = useState<ClaudeInfo | null>(null)
  const [busy, setBusy] = useState(false)
  const [lines, setLines] = useState<string[]>([])
  const [msg, setMsg] = useState("")
  const [elapsed, setElapsed] = useState(0)

  const load = useCallback(() => {
    fetchClaudeInfo(machine.id)
      .then(setInfo)
      .catch(() => setInfo(null))
  }, [machine.id])

  useEffect(() => {
    let alive = true
    fetchClaudeLatest().then((v) => alive && setLatest(v)).catch(() => {})
    return () => {
      alive = false
    }
  }, [])

  useEffect(() => {
    load()
  }, [load, machine.claude_version])

  // 升级中每秒报时:进度感的一半来自时间在走
  useEffect(() => {
    if (!busy) return
    const t = setInterval(() => setElapsed((s) => s + 1), 1000)
    return () => clearInterval(t)
  }, [busy])

  /** 跟随一次安装/升级任务直到终态。 */
  async function follow() {
    setBusy(true)
    setElapsed(0)
    setMsg("")
    try {
      const last = await upgradeClaudeStream(machine.id, (e) => {
        if (e.type === "start") {
          setLines([`→ 开始(节点上${e.found ? `找到 ${e.bin}` : "尚未安装"})…`])
        } else if (e.type === "log") {
          setLines((xs) => [...xs.slice(-40), e.line])
        } else if (e.type === "done") {
          setLines((xs) => [
            ...xs.slice(-40),
            e.changed ? `✓ 完成:${e.before ?? "未安装"} → ${e.after}` : `✓ 已是最新(${e.after})`,
          ])
        } else if (e.type === "error") {
          setLines((xs) => [...xs.slice(-40), `✗ ${e.message}`])
        }
      })
      if (last.type === "done") {
        setMsg(last.changed ? `已升级到 ${last.after}` : `已是最新版本(${last.after})`)
        onDone()
      } else if (last.type === "error") {
        setMsg(last.message)
      }
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "安装/升级失败")
    } finally {
      setBusy(false)
      load()
    }
  }

  // 刷新页面时任务还在节点上跑:接上它,别让用户以为没在动
  useEffect(() => {
    if (info?.job?.state === "running" && !busy) void follow()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在首次读到「进行中」时接上
  }, [info?.job?.state, info?.job?.started_at_ms])

  async function run() {
    if (busy) return
    const kind = info?.install_kind
    const install = kind === "none"
    const ok = window.confirm(
      install
        ? `在「${machine.name}」上安装 Claude Code?\n安装到平台目录(不改动系统环境),约 1-3 分钟。`
        : `升级「${machine.name}」上的 Claude Code?\n原地升级 ${info?.bin ?? "节点上的 claude"}(沿用原路径),` +
            "约 1-3 分钟;运行中的会话不受影响,新会话用新版本。",
    )
    if (ok) void follow()
  }

  const kind = info?.source === "node" ? info.install_kind : null
  const where =
    kind === "none"
      ? "未安装"
      : kind === "managed"
        ? "平台托管"
        : kind === "npm_global"
          ? "节点已有 · npm 全局"
          : kind === "native"
            ? "官方安装器"
            : kind === "unknown"
              ? "认不出安装方式"
              : info?.source === "assessment"
                ? "体检记录"
                : "未上报"
  const running = busy || info?.job?.state === "running"
  const version = info?.version ?? machine.claude_version ?? null
  const outdated = latest != null && version != null && version !== latest
  const upToDate = latest != null && version != null && version === latest
  const canAct = info?.source === "node" && machine.online && kind !== "unknown"

  return (
    <div className="mt-2 text-[12px]">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-muted-foreground">Claude Code</span>
        <span className={version ? "font-mono" : "text-muted-foreground"}>{version ?? where}</span>
        {version && <span className="text-muted-foreground/70">· {where}</span>}
        {latest && outdated && (
          <span className="text-muted-foreground">
            → 最新 <span className="font-mono">{latest}</span>
          </span>
        )}
        {canAct && !upToDate && !running && (
          <button
            onClick={() => void run()}
            title={
              kind === "none"
                ? "节点上没有 Claude Code:安装到平台目录"
                : "在节点上原地升级,沿用原路径"
            }
            className="flex h-6.5 items-center gap-1 rounded-md border border-border px-2 text-[11.5px] transition-colors hover:bg-muted"
          >
            <ArrowUpCircle className="size-3" strokeWidth={1.75} />
            {kind === "none" ? "安装" : outdated ? "升级" : "安装/升级"}
          </button>
        )}
        {running && (
          <span className="flex items-center gap-1 text-primary">
            <ArrowUpCircle className="size-3 animate-pulse" strokeWidth={1.75} />
            {busy ? `进行中 ${elapsed}s` : "节点上进行中…"}
          </span>
        )}
        {kind === "unknown" && (
          <span className="text-accent-foreground" title={info?.bin ?? ""}>
            请在该机器上手动升级
          </span>
        )}
        {msg && <span className="break-all text-muted-foreground">{msg}</span>}
      </div>
      {info?.bin && kind !== "none" && (
        <p className="mt-0.5 truncate font-mono text-[10.5px] text-muted-foreground/70" title={info.bin}>
          {info.bin}
        </p>
      )}
      {(running || lines.length > 0) && (
        <pre className="mt-1.5 max-h-44 overflow-y-auto rounded-md bg-muted/60 px-2.5 py-1.5 font-mono text-[10.5px] leading-relaxed text-muted-foreground">
          {lines.join("\n")}
        </pre>
      )}
    </div>
  )
}
