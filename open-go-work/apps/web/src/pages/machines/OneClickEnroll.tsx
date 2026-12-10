/** 一键接入(SSH):表单 -> 进度 -> 结果。
 *  凭据只存在本组件的 state 里,关闭对话框(组件卸载)即清空;只在发起任务的那一次请求里出现。
 *  业务规则(进度映射、错误呈现、校验、请求体)在 lib/enrollJob.ts,展示规则(哪个按钮是主按钮、
 *  标题怎么说)在 lib/enrollView.ts,这里只做编排。 */
import { useEffect, useId, useRef, useState } from "react"
import { LockKeyhole } from "lucide-react"
import { NeedKeyError } from "@/lib/api"
import {
  ENROLL_FIELD_ORDER,
  buildEnrollJobBody,
  describeJobError,
  enrollFieldErrors,
  isLoopbackServerUrl,
  isTerminal,
  progressStatuses,
  type EnrollField,
  type EnrollForm,
  type EnrollJobView,
} from "@/lib/enrollJob"
import { formatElapsed, progressAnnouncement, resultActions, resultHeadline, sshAddress, type ResultAction } from "@/lib/enrollView"
import { ApiRequestError } from "@/lib/machines"
import { cancelEnrollJob, fetchEnrollJob, startEnrollJob } from "@/lib/machinesApi"
import { cn } from "@/lib/utils"
import { ACTION_FULL, ACTION_SPLIT, ActionButton, ActionRow, Notice, SheetBody, SheetFooter } from "./enrollKit"
import { AssessmentList, LiveLog, ResultBanner, StepStrip, StepTrack, TerminalLog } from "./EnrollProgress"
import { OneClickForm } from "./OneClickForm"
import { ReinstallConfirm } from "./ReinstallConfirm"

/** 进度轮询间隔:接入任务以秒计,1 秒足够跟上 OGW-STEP。 */
const POLL_MS = 1000
/** 计时器刷新节拍 */
const ELAPSED_TICK_MS = 1000

/** form:填表;running:任务进行中;finished:到达终态 */
export type EnrollStage = "form" | "running" | "finished"

/** 发起任务的几种方式,决定请求体里的 replace_host_key / reinstall */
type LaunchKind = "start" | "retry" | "trust_host_key" | "reinstall"

const LAUNCH_FLAGS: Record<LaunchKind, { replaceHostKey: boolean; reinstall: boolean }> = {
  start: { replaceHostKey: false, reinstall: false },
  retry: { replaceHostKey: false, reinstall: false },
  trust_host_key: { replaceHostKey: true, reinstall: false },
  reinstall: { replaceHostKey: false, reinstall: true },
}

/** 取当前时间:只在事件与定时器回调里调用(渲染期不读时钟,计时显示走 now 状态) */
function currentTime(): number {
  return Date.now()
}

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

function firstInvalid(form: EnrollForm): EnrollField | null {
  const errors = enrollFieldErrors(form)
  return ENROLL_FIELD_ORDER.find((field) => errors[field] !== undefined) ?? null
}

export interface OneClickEnrollProps {
  /** 任务到达终态时调用一次(刷新机器列表) */
  onFinished: () => void
  onViewMachine: (machineId: string) => void
  onClose: () => void
  /** 阶段变化时通知外壳:进行中要藏起「一键/手动」切换,并防止误触遮罩关掉进度 */
  onStageChange?: (stage: EnrollStage) => void
}

export function OneClickEnroll({ onFinished, onViewMachine, onClose, onStageChange }: OneClickEnrollProps) {
  const uid = useId()
  const formId = `${uid}-form`
  const fieldId = (field: string) => `${uid}-${field}`

  const [form, setForm] = useState<EnrollForm>(emptyForm)
  // 先不打扰:第一次提交之后才显示内联错误,之后随输入实时消失
  const [showErrors, setShowErrors] = useState(false)
  const [serverUrlOpen, setServerUrlOpen] = useState(() => isLoopbackServerUrl(window.location.origin))
  const [jobId, setJobId] = useState<string | null>(null)
  const [view, setView] = useState<EnrollJobView | null>(null)
  const [launching, setLaunching] = useState<LaunchKind | null>(null)
  const [msg, setMsg] = useState("")
  const [startedAt, setStartedAt] = useState(0)
  const [finishedAt, setFinishedAt] = useState<number | null>(null)
  const [now, setNow] = useState(currentTime)
  const [cancelStep, setCancelStep] = useState<"idle" | "confirming" | "cancelling">("idle")
  const [confirmReinstall, setConfirmReinstall] = useState(false)
  const nameRef = useRef<HTMLInputElement>(null)

  // 父组件每次重渲染都会换回调引用;用 ref 承接,避免轮询定时器被反复重建
  const onFinishedRef = useRef(onFinished)
  const onStageChangeRef = useRef(onStageChange)
  useEffect(() => {
    onFinishedRef.current = onFinished
    onStageChangeRef.current = onStageChange
  })

  const terminal = view !== null && isTerminal(view.state)
  const stage: EnrollStage = jobId === null ? "form" : terminal ? "finished" : "running"

  useEffect(() => {
    onStageChangeRef.current?.(stage)
  }, [stage])

  // 只在精确指针(鼠标)设备上自动聚焦:手机上一打开就弹键盘会盖住半个对话框
  useEffect(() => {
    if (stage === "form" && window.matchMedia("(pointer: fine)").matches) nameRef.current?.focus()
  }, [stage])

  const patch = (changes: Partial<EnrollForm>) => setForm((current) => ({ ...current, ...changes }))

  function focusField(field: EnrollField) {
    if (field === "serverUrl") setServerUrlOpen(true)
    // 折叠区刚展开时输入框还没挂上,等一帧再聚焦
    window.requestAnimationFrame(() => document.getElementById(fieldId(field))?.focus())
  }

  async function launch(kind: LaunchKind) {
    const invalid = firstInvalid(form)
    if (invalid) {
      setShowErrors(true)
      if (jobId === null) focusField(invalid)
      else setMsg("表单内容有误,请返回修改")
      return
    }
    const flags = LAUNCH_FLAGS[kind]
    setLaunching(kind)
    setMsg("")
    try {
      const created = await startEnrollJob(buildEnrollJobBody(form, flags.replaceHostKey, flags.reinstall))
      setView(null)
      const launchedAt = currentTime()
      setStartedAt(launchedAt)
      setNow(launchedAt)
      setFinishedAt(null)
      setCancelStep("idle")
      setConfirmReinstall(false)
      setJobId(created.job_id)
    } catch (e) {
      if (!(e instanceof NeedKeyError)) setMsg(errorText(e, "发起接入失败"))
    } finally {
      setLaunching(null)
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
          setFinishedAt((current) => current ?? currentTime())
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

  useEffect(() => {
    if (stage !== "running") return
    const id = window.setInterval(() => setNow(currentTime()), ELAPSED_TICK_MS)
    return () => window.clearInterval(id)
  }, [stage])

  async function cancel() {
    if (jobId === null) return
    setCancelStep("cancelling")
    try {
      await cancelEnrollJob(jobId)
    } catch (e) {
      setCancelStep("idle")
      if (!(e instanceof NeedKeyError)) setMsg(errorText(e, "取消失败"))
    }
  }

  function backToForm() {
    setJobId(null)
    setView(null)
    setMsg("")
    setCancelStep("idle")
  }

  function runAction(action: ResultAction) {
    if (action.kind === "view_machine") {
      if (action.machineId) onViewMachine(action.machineId)
      return
    }
    if (action.kind === "close") return onClose()
    if (action.kind === "edit_form") return backToForm()
    // 破坏性操作:先在应用内说清楚后果再做
    if (action.kind === "reinstall") return setConfirmReinstall(true)
    void launch(action.kind)
  }

  const errors = showErrors ? enrollFieldErrors(form) : {}
  const address = sshAddress(form)

  if (stage === "form") {
    return (
      <>
        <SheetBody>
          <OneClickForm
            formId={formId}
            form={form}
            errors={errors}
            fieldId={fieldId}
            serverUrlOpen={serverUrlOpen}
            onToggleServerUrl={() => setServerUrlOpen((open) => !open)}
            nameRef={nameRef}
            onPatch={patch}
            onSubmit={() => void launch("start")}
          />
        </SheetBody>
        <SheetFooter className="space-y-3">
          {msg && <Notice tone="bad">{msg}</Notice>}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2.5 sm:flex-nowrap sm:justify-between">
            <p className="flex basis-full items-center gap-1.5 text-[11.5px] text-muted-foreground sm:basis-auto">
              <LockKeyhole aria-hidden className="size-3.5 shrink-0" />
              凭据只用于这一次接入,不会保存
            </p>
            <ActionButton type="submit" form={formId} tone="primary" loading={launching === "start"} className={ACTION_FULL}>
              {launching === "start" ? "正在发起…" : "开始接入"}
            </ActionButton>
          </div>
        </SheetFooter>
      </>
    )
  }

  const statuses = progressStatuses(view ?? { state: "connecting", step: null })
  const elapsed = formatElapsed((finishedAt ?? now) - startedAt)
  const headline = view ? resultHeadline(view, form.name) : null
  const described = view?.error ? describeJobError(view.error) : null
  const actions = view ? resultActions(view) : []
  const busy = launching !== null
  const machineName = form.name.trim()

  return (
    <>
      <SheetBody className="relative">
        {/* 换步时才变化的读屏播报;日志区本身不播报,免得每秒被打断。终态由结果标题自己的 role 播报 */}
        <p aria-live="polite" className="sr-only">
          {stage === "running" ? progressAnnouncement(statuses) : ""}
        </p>

        {stage === "running" || headline === null ? (
          <div key="running" className="anim-fade space-y-5 pt-1">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate text-[15px] font-semibold leading-snug">正在接入 {machineName}</p>
                <p className="mt-0.5 truncate font-mono text-[12px] text-muted-foreground">{address}</p>
              </div>
              <p className="shrink-0 pt-0.5 text-[12px] tabular-nums text-muted-foreground" aria-label={`已用时间 ${elapsed}`}>
                已用 <span className="text-foreground/85">{elapsed}</span>
              </p>
            </div>
            <StepTrack statuses={statuses} />
            <LiveLog lines={view?.log ?? []} />
          </div>
        ) : (
          <div key={`finished-${jobId}`} className="space-y-5 pt-1">
            <ResultBanner
              headline={headline}
              detail={view?.state === "failed" ? view.error?.message || undefined : address}
              hint={
                view?.state === "cancelled"
                  ? "任务停在了中途;返回修改后可以重新接入"
                  : view?.state === "failed"
                    ? (described?.hint ?? "原因见下面的日志")
                    : undefined
              }
            />
            <StepStrip statuses={statuses} elapsed={elapsed} />
            {view?.assessment && view.assessment.items.length > 0 && <AssessmentList items={view.assessment.items} />}
            {view && view.log.length > 0 && <TerminalLog lines={view.log} defaultOpen={view.state === "failed"} />}
          </div>
        )}
      </SheetBody>

      <SheetFooter className="space-y-3">
        {msg && <Notice tone="bad">{msg}</Notice>}
        {stage === "running" ? (
          cancelStep === "confirming" ? (
            <div className="anim-fade flex flex-wrap items-center gap-x-3 gap-y-2.5 sm:flex-nowrap sm:justify-between">
              <p className="basis-full text-[13px] text-foreground/85 sm:basis-auto">停止这次接入?之后可以返回修改再重新开始。</p>
              <ActionRow className="basis-full sm:basis-auto">
                <ActionButton tone="secondary" className={ACTION_SPLIT} onClick={() => setCancelStep("idle")} autoFocus>
                  继续接入
                </ActionButton>
                <ActionButton tone="danger" className={ACTION_SPLIT} onClick={() => void cancel()}>
                  停止接入
                </ActionButton>
              </ActionRow>
            </div>
          ) : (
            <ActionRow>
              <ActionButton
                tone="secondary"
                className={ACTION_FULL}
                loading={cancelStep === "cancelling"}
                onClick={() => setCancelStep("confirming")}
              >
                {cancelStep === "cancelling" ? "正在停止…" : "取消接入"}
              </ActionButton>
            </ActionRow>
          )
        ) : (
          <ActionRow className="anim-fade">
            {actions.map((action) => (
              <ActionButton
                key={action.kind}
                tone={action.emphasis}
                disabled={busy && launching !== action.kind}
                loading={launching !== null && launching === action.kind}
                onClick={() => runAction(action)}
                className={cn(
                  action.emphasis === "primary" ? ACTION_FULL : ACTION_SPLIT,
                  action.emphasis === "danger" && "sm:mr-auto",
                  // 手机上标题栏已有关闭按钮;有别的出路时不再占一格
                  action.kind === "close" && action.emphasis !== "primary" && "max-sm:hidden",
                )}
              >
                {action.label}
              </ActionButton>
            ))}
          </ActionRow>
        )}
      </SheetFooter>

      {confirmReinstall && (
        <ReinstallConfirm
          machineName={machineName}
          address={address}
          busy={launching === "reinstall"}
          onCancel={() => setConfirmReinstall(false)}
          onConfirm={() => void launch("reinstall")}
        />
      )}
    </>
  )
}
