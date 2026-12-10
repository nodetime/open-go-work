/** 一键接入(SSH):表单 -> 进度 -> 结果。
 *  凭据只存在本组件的 state 里,关闭对话框(组件卸载)即清空;只在发起任务的那一次请求里出现。
 *  业务规则(进度映射、错误呈现、校验、请求体)都在 lib/enrollJob.ts,这里只做呈现。 */
import { useEffect, useRef, useState } from "react"
import { Check, Circle, Loader2, X } from "lucide-react"
import { NeedKeyError } from "@/lib/api"
import {
  ENROLL_PROGRESS,
  buildEnrollJobBody,
  describeJobError,
  isLoopbackServerUrl,
  isTerminal,
  nodeIdFromMessage,
  REINSTALL_CONFIRM,
  progressStatuses,
  validateEnrollForm,
  type EnrollForm,
  type EnrollJobView,
  type ProgressStatus,
} from "@/lib/enrollJob"
import { ApiRequestError, KIND_LABEL, gradeItem, sortAssessmentItems } from "@/lib/machines"
import { cancelEnrollJob, fetchEnrollJob, startEnrollJob } from "@/lib/machinesApi"
import { cn } from "@/lib/utils"
import { GradeChip } from "./GradeChip"

/** 进度轮询间隔:接入任务以秒计,1 秒足够跟上 OGW-STEP。 */
const POLL_MS = 1000
const INPUT_CLASS =
  "h-9 w-full rounded-md border border-input bg-background px-2.5 text-[13px] text-foreground outline-none focus:border-primary/50"
const PRIMARY_BUTTON =
  "flex h-9 items-center gap-1.5 rounded-md bg-primary px-4 text-[13px] font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
const SECONDARY_BUTTON = "h-9 rounded-md border border-border px-4 text-[13px] transition-colors hover:bg-muted"

function emptyForm(): EnrollForm {
  return {
    name: "",
    label: "remote",
    host: "",
    port: "22",
    user: "root",
    authMethod: "password",
    password: "",
    privateKey: "",
    keyPath: "",
    passphrase: "",
    workDir: "",
    serverUrl: window.location.origin,
  }
}

function errorText(e: unknown, fallback: string): string {
  if (e instanceof ApiRequestError && e.code) {
    const described = describeJobError({ code: e.code, message: e.message })
    return `${described.title}:${described.hint}`
  }
  return e instanceof Error ? e.message : fallback
}

export interface OneClickEnrollProps {
  /** 任务到达终态时调用一次(刷新机器列表) */
  onFinished: () => void
  onViewMachine: (machineId: string) => void
  onClose: () => void
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1.5 text-xs text-muted-foreground">
      {label}
      {children}
    </label>
  )
}

function StepIcon({ status }: { status: ProgressStatus }) {
  if (status === "done") return <Check className="size-3.5 text-grow-ink" />
  if (status === "active") return <Loader2 className="size-3.5 animate-spin text-primary" />
  if (status === "failed") return <X className="size-3.5 text-destructive" />
  return <Circle className="size-3 text-muted-foreground/50" />
}

export function OneClickEnroll({ onFinished, onViewMachine, onClose }: OneClickEnrollProps) {
  const [form, setForm] = useState<EnrollForm>(emptyForm)
  const [jobId, setJobId] = useState<string | null>(null)
  const [view, setView] = useState<EnrollJobView | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")
  const logRef = useRef<HTMLPreElement>(null)
  // 父组件每次重渲染都会换回调引用;用 ref 承接,避免轮询定时器被反复重建
  const onFinishedRef = useRef(onFinished)
  useEffect(() => {
    onFinishedRef.current = onFinished
  })

  const patch = (changes: Partial<EnrollForm>) => setForm((current) => ({ ...current, ...changes }))

  async function submit(replaceHostKey: boolean, reinstall = false) {
    const problem = validateEnrollForm(form)
    if (problem) return setMsg(problem)
    setBusy(true)
    setMsg("")
    try {
      const created = await startEnrollJob(buildEnrollJobBody(form, replaceHostKey, reinstall))
      setView(null)
      setJobId(created.job_id)
    } catch (e) {
      if (!(e instanceof NeedKeyError)) setMsg(errorText(e, "发起接入失败"))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (jobId === null) return
    let stopped = false
    let timer: number | undefined
    const tick = async () => {
      try {
        const next = await fetchEnrollJob(jobId)
        if (stopped) return
        setView(next)
        if (isTerminal(next.state)) {
          window.clearInterval(timer)
          onFinishedRef.current()
        }
      } catch (e) {
        if (!stopped && !(e instanceof NeedKeyError)) setMsg(errorText(e, "进度拉取失败"))
      }
    }
    void tick()
    timer = window.setInterval(() => void tick(), POLL_MS)
    return () => {
      stopped = true
      window.clearInterval(timer)
    }
  }, [jobId])

  const logLength = view?.log.length ?? 0
  useEffect(() => {
    const node = logRef.current
    if (node) node.scrollTop = node.scrollHeight
  }, [logLength])

  async function cancel() {
    if (jobId === null) return
    try {
      await cancelEnrollJob(jobId)
    } catch (e) {
      if (!(e instanceof NeedKeyError)) setMsg(errorText(e, "取消失败"))
    }
  }

  function reinstallNow() {
    // 破坏性操作:先说清楚后果再做
    if (window.confirm(REINSTALL_CONFIRM)) void submit(false, true)
  }

  function backToForm() {
    setJobId(null)
    setView(null)
    setMsg("")
  }

  if (jobId === null) {
    return (
      <div className="space-y-3.5 px-5 pb-5">
        <Field label="机器名称(必填,列表和项目归属里显示的就是它)">
          <input
            className={cn(INPUT_CLASS, "font-mono")}
            placeholder="如 ali-prod"
            value={form.name}
            onChange={(e) => patch({ name: e.target.value })}
          />
        </Field>
        <fieldset className="space-y-1.5">
          <legend className="text-xs text-muted-foreground">机器类别</legend>
          <div className="grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
            {(["local", "remote"] as const).map((key) => (
              <button
                key={key}
                type="button"
                onClick={() => patch({ label: key })}
                className={cn(
                  "rounded-md py-1.5 text-[13px] transition-colors",
                  form.label === key ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {KIND_LABEL[key]}
              </button>
            ))}
          </div>
        </fieldset>
        <div className="grid grid-cols-[1fr_5rem_8rem] gap-2">
          <Field label="主机">
            <input className={cn(INPUT_CLASS, "font-mono")} placeholder="1.2.3.4" value={form.host} onChange={(e) => patch({ host: e.target.value })} />
          </Field>
          <Field label="端口">
            <input className={cn(INPUT_CLASS, "font-mono")} inputMode="numeric" value={form.port} onChange={(e) => patch({ port: e.target.value })} />
          </Field>
          <Field label="用户名">
            <input className={cn(INPUT_CLASS, "font-mono")} value={form.user} onChange={(e) => patch({ user: e.target.value })} />
          </Field>
        </div>
        <fieldset className="space-y-1.5">
          <legend className="text-xs text-muted-foreground">认证方式</legend>
          <div className="grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
            {(["password", "key"] as const).map((method) => (
              <button
                key={method}
                type="button"
                onClick={() => patch({ authMethod: method })}
                className={cn(
                  "rounded-md py-1.5 text-[13px] transition-colors",
                  form.authMethod === method ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {method === "password" ? "密码" : "私钥"}
              </button>
            ))}
          </div>
          {form.authMethod === "password" ? (
            <input
              type="password"
              autoComplete="off"
              className={INPUT_CLASS}
              placeholder="SSH 密码"
              value={form.password}
              onChange={(e) => patch({ password: e.target.value })}
            />
          ) : (
            <div className="space-y-2">
              <textarea
                className="h-24 w-full rounded-md border border-input bg-background p-2.5 font-mono text-[11px] text-foreground outline-none focus:border-primary/50"
                placeholder="粘贴私钥内容(-----BEGIN ... PRIVATE KEY-----)"
                value={form.privateKey}
                onChange={(e) => patch({ privateKey: e.target.value })}
              />
              <input
                className={cn(INPUT_CLASS, "font-mono")}
                placeholder="或:控制面机器上的私钥文件路径,如 /root/.ssh/id_ed25519"
                value={form.keyPath}
                onChange={(e) => patch({ keyPath: e.target.value })}
              />
              <input
                type="password"
                autoComplete="off"
                className={INPUT_CLASS}
                placeholder="私钥口令(没有就留空)"
                value={form.passphrase}
                onChange={(e) => patch({ passphrase: e.target.value })}
              />
            </div>
          )}
          <p className="text-[11px] text-muted-foreground">凭据只用于这一次接入,不会保存;接入后节点自己回连控制面。</p>
        </fieldset>
        <Field label="工作目录(远端项目放在这里,缺省 ~/workspace,不存在会自动创建)">
          <input className={cn(INPUT_CLASS, "font-mono")} placeholder="~/workspace" value={form.workDir} onChange={(e) => patch({ workDir: e.target.value })} />
        </Field>
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer select-none">回连地址(远端机器用它访问控制面)</summary>
          <div className="mt-1.5 space-y-1.5">
            <input className={cn(INPUT_CLASS, "font-mono")} value={form.serverUrl} onChange={(e) => patch({ serverUrl: e.target.value })} />
          </div>
        </details>
        {isLoopbackServerUrl(form.serverUrl) && (
          <p className="rounded-md bg-accent/15 px-2.5 py-2 text-[12px] text-accent-foreground">
            回连地址是回环地址,远端机器访问不到它。请改成远端能访问的控制面地址(展开上面的「回连地址」)。
          </p>
        )}
        {msg && <p className="text-[11px] text-destructive">{msg}</p>}
        <div className="flex justify-end pt-1">
          <button onClick={() => void submit(false)} disabled={busy} className={PRIMARY_BUTTON}>
            {busy && <Loader2 className="size-3.5 animate-spin" />}
            开始接入
          </button>
        </div>
      </div>
    )
  }

  const statuses = progressStatuses(view ?? { state: "connecting", step: null })
  const terminal = view !== null && isTerminal(view.state)
  const described = view?.error ? describeJobError(view.error) : null
  const assessment = view?.assessment ?? null

  return (
    <div className="space-y-3 px-5 pb-5">
      <ol className="grid grid-cols-2 gap-x-3 gap-y-1.5">
        {ENROLL_PROGRESS.map((row, index) => (
          <li key={row.key} className="flex items-center gap-1.5 text-[12px]">
            <StepIcon status={statuses[index] ?? "pending"} />
            <span className={cn(statuses[index] === "pending" && "text-muted-foreground")}>{row.label}</span>
          </li>
        ))}
      </ol>
      <pre
        ref={logRef}
        className="max-h-44 overflow-auto rounded-md bg-muted px-2.5 py-2 font-mono text-[11px] leading-relaxed text-foreground/85"
      >
        {view && view.log.length > 0 ? view.log.map((line) => line.text).join("\n") : "正在连接…"}
      </pre>

      {view?.state === "done" && (
        <p className="rounded-md bg-grow/15 px-2.5 py-2 text-[13px] font-medium text-grow-ink">[通过] {form.name.trim()} 已接入</p>
      )}
      {described && (
        <div className="space-y-1 rounded-md bg-destructive/10 px-2.5 py-2">
          <p className="text-[13px] font-medium text-destructive">[未通过] {described.title}</p>
          {view?.error?.message && <p className="break-words text-[12px] text-foreground/85">{view.error.message}</p>}
          <p className="text-[12px] text-muted-foreground">{described.hint}</p>
        </div>
      )}
      {view?.state === "cancelled" && <p className="text-[13px] text-muted-foreground">已取消</p>}
      {terminal && assessment && (
        <ul className="space-y-1.5">
          {sortAssessmentItems(assessment.items).map((item) => (
            <li key={item.id} className="flex items-start gap-2 text-[12px]">
              <GradeChip grade={gradeItem(item)} />
              <span className="min-w-0">
                <span className="font-mono">{item.id}</span> {item.detail}
                {!item.ok && item.fix && <code className="mt-0.5 block break-words font-mono text-[11px] text-muted-foreground">{item.fix}</code>}
              </span>
            </li>
          ))}
        </ul>
      )}
      {msg && <p className="text-[11px] text-destructive">{msg}</p>}

      <div className="flex flex-wrap justify-end gap-2 pt-1">
        {!terminal && (
          <button onClick={() => void cancel()} className={SECONDARY_BUTTON}>
            取消
          </button>
        )}
        {terminal && view?.state !== "done" && (
          <button onClick={backToForm} className={SECONDARY_BUTTON}>
            修改表单
          </button>
        )}
        {described?.action === "retry" && (
          <button onClick={() => void submit(false)} disabled={busy} className={PRIMARY_BUTTON}>
            重新检查并接入
          </button>
        )}
        {described?.reinstallable && (
          <button onClick={reinstallNow} disabled={busy} className={SECONDARY_BUTTON}>
            吊销并重装
          </button>
        )}
        {described?.action === "trust_host_key" && (
          <button onClick={() => void submit(true)} disabled={busy} className={PRIMARY_BUTTON}>
            信任新指纹并重试
          </button>
        )}
        {described?.action === "view_machine" && view?.error && nodeIdFromMessage(view.error.message) !== null && (
          <button onClick={() => onViewMachine(String(nodeIdFromMessage(view.error?.message ?? "")))} className={PRIMARY_BUTTON}>
            查看机器
          </button>
        )}
        {view?.state === "done" && view.node_id !== null && (
          <button onClick={() => onViewMachine(String(view.node_id))} className={PRIMARY_BUTTON}>
            查看机器
          </button>
        )}
        {terminal && (
          <button onClick={onClose} className={SECONDARY_BUTTON}>
            关闭
          </button>
        )}
      </div>
    </div>
  )
}
