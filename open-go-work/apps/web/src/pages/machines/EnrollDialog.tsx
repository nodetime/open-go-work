/** 「接入新机器」对话框外壳:一键接入(SSH)/ 手动接入 两种方式。
 *  手机上是贴底的抽屉,桌面是居中卡片;标题与底部操作栏固定,只滚中间。
 *  关闭即卸载内容:凭据、令牌随之清空,不靠 effect 手动复位。 */
import { useId, useState } from "react"
import { X } from "lucide-react"
import { useFocusTrap } from "@/hooks/useFocusTrap"
import { ENROLL_TOKEN_NOTE, INSTALL_HINT, KIND_LABEL, buildEnrollCommand, isValidMachineName, type EnrollLabel } from "@/lib/machines"
import { issueEnrollToken, type EnrollToken } from "@/lib/machinesApi"
import { cn } from "@/lib/utils"
import { ACTION_FULL, ActionButton, CopyButton, FormField, INPUT_CLASS, Notice, Segmented, SheetBody, SheetFooter } from "./enrollKit"
import { OneClickEnroll, type EnrollStage } from "./OneClickEnroll"

type EnrollMode = "oneclick" | "manual"

const MODE_OPTIONS = [
  { value: "oneclick", label: "一键接入(SSH)" },
  { value: "manual", label: "手动接入" },
] as const

const LABEL_OPTIONS = [
  { value: "local", label: KIND_LABEL.local },
  { value: "remote", label: KIND_LABEL.remote },
] as const

const NAME_RULE = "名称只能用字母、数字、点、下划线、短横线(1-64 位)"

export interface EnrollDialogProps {
  open: boolean
  onClose: () => void
  onIssued: () => void
  onViewMachine: (machineId: string) => void
}

export function EnrollDialog(props: EnrollDialogProps) {
  if (!props.open) return null
  return <EnrollDialogContent {...props} />
}

function EnrollDialogContent({ onClose, onIssued, onViewMachine }: EnrollDialogProps) {
  const titleId = useId()
  const [mode, setMode] = useState<EnrollMode>("oneclick")
  const [stage, setStage] = useState<EnrollStage>("form")
  const { ref: trapRef, onKeyDown: onTrapKeyDown } = useFocusTrap<HTMLDivElement>({ active: true, onEscape: onClose })
  const showModeSwitch = mode === "manual" || stage === "form"

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center sm:items-center sm:p-6">
      <div
        aria-hidden
        // 任务进行中点遮罩不关:误触会丢掉进度视图(任务本身仍在后台跑),要关请用关闭按钮或 Esc
        onClick={stage === "running" ? undefined : onClose}
        className="anim-fade absolute inset-0 bg-[rgb(20_36_28/0.42)] backdrop-blur-[2px]"
      />
      <div
        ref={trapRef}
        onKeyDown={onTrapKeyDown}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        // overflow-clip 而非 hidden:hidden 仍可被 focus() 程序化滚动,聚焦出错字段时会把底栏顶出可视区
        className={cn(
          "anim-fade-up relative flex max-h-[92dvh] w-full flex-col overflow-clip rounded-t-2xl border border-border bg-card outline-none",
          "shadow-[0_24px_60px_-20px_rgb(30_58_46/0.45)] sm:max-h-[min(88dvh,50rem)] sm:max-w-lg sm:rounded-xl",
        )}
      >
        <div className="shrink-0 px-4 pt-3 sm:px-5 sm:pt-4">
          <div className="flex items-center justify-between gap-3">
            <h2 id={titleId} className="text-[16px] font-semibold tracking-tight">
              接入新机器
            </h2>
            <button
              type="button"
              aria-label="关闭"
              onClick={onClose}
              className="-mr-2 flex size-10 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35 sm:size-8"
            >
              <X aria-hidden className="size-4" />
            </button>
          </div>
          {showModeSwitch ? (
            <Segmented name={`${titleId}-mode`} legend="接入方式" value={mode} options={MODE_OPTIONS} onChange={setMode} className="mb-4 mt-3" />
          ) : (
            <div className="h-3" />
          )}
        </div>

        {mode === "oneclick" ? (
          <OneClickEnroll onFinished={onIssued} onViewMachine={onViewMachine} onClose={onClose} onStageChange={setStage} />
        ) : (
          <ManualEnroll onIssued={onIssued} onClose={onClose} />
        )}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ 手动接入

type ManualPhase = { kind: "form" } | { kind: "issued"; token: EnrollToken; name: string; label: EnrollLabel }

interface ManualEnrollProps {
  onIssued: () => void
  onClose: () => void
}

function errorText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback
}

function ManualEnroll({ onIssued, onClose }: ManualEnrollProps) {
  const uid = useId()
  const formId = `${uid}-form`
  const nameId = `${uid}-name`
  const [name, setName] = useState("")
  const [label, setLabel] = useState<EnrollLabel>("local")
  const [phase, setPhase] = useState<ManualPhase>({ kind: "form" })
  const [busy, setBusy] = useState(false)
  const [nameError, setNameError] = useState("")
  const [msg, setMsg] = useState("")

  async function issue() {
    const trimmed = name.trim()
    if (!isValidMachineName(trimmed)) {
      setNameError(NAME_RULE)
      document.getElementById(nameId)?.focus()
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

  if (phase.kind === "issued") {
    const command = buildEnrollCommand({ serverOrigin: window.location.origin, token: phase.token.token, name: phase.name, label: phase.label })
    return (
      <>
        <SheetBody>
          <div className="anim-fade-up space-y-3 pt-1">
            <p className="text-[13px] leading-relaxed text-foreground/85">{INSTALL_HINT}</p>
            <div className="flex items-start gap-1 rounded-lg border border-border/70 bg-paper py-1.5 pl-3 pr-1.5">
              <pre className="min-w-0 flex-1 select-all whitespace-pre-wrap break-all py-1 font-mono text-[11.5px] leading-relaxed">{command}</pre>
              <CopyButton text={command} label="复制启动命令" caption="复制" />
            </div>
            <Notice tone="warn">{ENROLL_TOKEN_NOTE}</Notice>
          </div>
        </SheetBody>
        <SheetFooter>
          <div className="flex justify-end">
            <ActionButton tone="primary" className={ACTION_FULL} onClick={onClose}>
              完成
            </ActionButton>
          </div>
        </SheetFooter>
      </>
    )
  }

  return (
    <>
      <SheetBody>
        <form
          id={formId}
          noValidate
          className="anim-fade space-y-5 pt-1"
          onSubmit={(event) => {
            event.preventDefault()
            if (!busy) void issue()
          }}
        >
          <FormField id={nameId} label="名称" required error={nameError || undefined} hint="列表和项目归属里显示的就是它,全局唯一">
            <input
              id={nameId}
              className={cn(INPUT_CLASS, "font-mono")}
              placeholder="如 mac-studio"
              autoComplete="off"
              spellCheck={false}
              aria-required
              aria-invalid={nameError ? true : undefined}
              aria-describedby={nameError ? `${nameId}-error` : `${nameId}-hint`}
              value={name}
              onChange={(e) => {
                setName(e.target.value)
                // 已经报过错时随输入实时复核,改对了立刻消失
                if (nameError) setNameError(isValidMachineName(e.target.value.trim()) ? "" : NAME_RULE)
              }}
            />
          </FormField>
          <div className="space-y-1.5">
            <p className="text-[12.5px] font-medium text-foreground/90">类别</p>
            <Segmented name={`${uid}-label`} legend="机器类别" value={label} options={LABEL_OPTIONS} onChange={setLabel} />
            <p className="text-[11.5px] text-muted-foreground">本机是和你同一网络的个人电脑,远端是云主机或托管机器;仅作标签,可事后修改</p>
          </div>
        </form>
      </SheetBody>
      <SheetFooter className="space-y-3">
        {msg && <Notice tone="bad">{msg}</Notice>}
        <div className="flex justify-end">
          <ActionButton type="submit" form={formId} tone="primary" loading={busy} className={ACTION_FULL}>
            签发启动令牌
          </ActionButton>
        </div>
      </SheetFooter>
    </>
  )
}
