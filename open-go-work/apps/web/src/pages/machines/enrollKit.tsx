/** 接入对话框的小部件:按钮、表单字段、分段选择、复制按钮、提示条、底部操作栏。
 *  只管长相与无障碍,不碰业务;一键接入与手动接入共用,保证两边的按钮、输入框一模一样。 */
import { useState, type ButtonHTMLAttributes, type ReactNode, type Ref } from "react"
import { Check, CircleAlert, Copy, Info, Loader2, TriangleAlert } from "lucide-react"
import { cn } from "@/lib/utils"

/** 复制成功的提示停留时长 */
const COPIED_FLASH_MS = 1500

// ------------------------------------------------------------------ 按钮

export type ButtonTone = "primary" | "secondary" | "danger" | "danger-solid" | "ghost"

const BUTTON_BASE =
  "relative inline-flex shrink-0 select-none items-center justify-center gap-1.5 rounded-md font-medium whitespace-nowrap " +
  "transition-[background-color,border-color,color,box-shadow,transform,filter] duration-150 ease-out " +
  "active:scale-[0.97] focus-visible:outline-none focus-visible:ring-[3px] " +
  "disabled:pointer-events-none disabled:opacity-55 motion-reduce:transition-none motion-reduce:active:scale-100"

// 移动端 40px 触控高度,桌面收回 36px;ghost 是行内小工具,桌面再矮一档
const BUTTON_TONE: Record<ButtonTone, string> = {
  primary:
    "h-10 px-4 text-[13px] sm:h-9 bg-primary text-primary-foreground shadow-[inset_0_-1px_0_rgb(0_0_0/0.08)] hover:brightness-[0.96] focus-visible:ring-ring/45",
  secondary: "h-10 px-4 text-[13px] sm:h-9 border border-border bg-card text-foreground hover:bg-muted focus-visible:ring-ring/35",
  danger:
    "h-10 px-4 text-[13px] sm:h-9 border border-destructive/35 bg-card text-destructive hover:bg-destructive/[0.07] focus-visible:ring-destructive/25",
  "danger-solid":
    "h-10 px-4 text-[13px] sm:h-9 bg-destructive text-destructive-foreground hover:brightness-110 focus-visible:ring-destructive/35",
  ghost: "h-10 px-2.5 text-[12px] sm:h-8 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring/35",
}

export interface ActionButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  tone?: ButtonTone
  /** 进行中:显示转圈并禁用,文案保留,用户知道是哪个按钮在跑 */
  loading?: boolean
  ref?: Ref<HTMLButtonElement>
}

export function ActionButton({ tone = "secondary", loading = false, className, children, disabled, type, ...rest }: ActionButtonProps) {
  return (
    <button
      type={type ?? "button"}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cn(BUTTON_BASE, BUTTON_TONE[tone], className)}
      {...rest}
    >
      {loading && <Loader2 aria-hidden className="size-3.5 animate-spin motion-reduce:animate-none" />}
      {children}
    </button>
  )
}

// ------------------------------------------------------------------ 输入框

/** 输入框统一外观;aria-invalid 时自动变红边,错误态不需要另传 class */
export const INPUT_CLASS =
  "h-10 w-full rounded-md border border-input bg-background px-3 text-[13px] text-foreground outline-none sm:h-9 " +
  "transition-[border-color,box-shadow] duration-150 placeholder:text-muted-foreground/55 " +
  "focus:border-ring focus:ring-[3px] focus:ring-ring/25 " +
  "aria-[invalid=true]:border-destructive/70 aria-[invalid=true]:focus:ring-destructive/15"

export interface FormFieldProps {
  id: string
  label: string
  required?: boolean
  /** 字段下方的常驻说明;有错误时让位给错误 */
  hint?: ReactNode
  error?: string
  /** 标签行右侧的小工具(如「从文件读取」) */
  aside?: ReactNode
  children: ReactNode
}

export function FormField({ id, label, required = false, hint, error, aside, children }: FormFieldProps) {
  return (
    <div className="space-y-1.5">
      <div className="flex min-h-5 items-end justify-between gap-2">
        <label htmlFor={id} className="text-[12.5px] font-medium text-foreground/90">
          {label}
          {required && (
            <>
              <span aria-hidden className="ml-0.5 text-destructive/80">*</span>
              <span className="sr-only">(必填)</span>
            </>
          )}
        </label>
        {aside}
      </div>
      {children}
      <FieldMessage id={id} hint={hint} error={error} />
    </div>
  )
}

export interface FieldMessageProps {
  id: string
  hint?: ReactNode
  error?: string
}

/** 错误与说明共用一个位置:错误出现时替换说明,版面不跳 */
export function FieldMessage({ id, hint, error }: FieldMessageProps) {
  if (error) {
    return (
      <p id={`${id}-error`} className="anim-fade flex items-start gap-1 text-[12px] leading-snug text-destructive">
        <CircleAlert aria-hidden className="mt-px size-3.5 shrink-0" />
        {error}
      </p>
    )
  }
  if (!hint) return null
  return (
    <p id={`${id}-hint`} className="text-[11.5px] leading-snug text-muted-foreground">
      {hint}
    </p>
  )
}

// ------------------------------------------------------------------ 分段选择

export interface SegmentOption<V extends string> {
  value: V
  label: string
}

export interface SegmentedProps<V extends string> {
  name: string
  /** 读屏用的组名;视觉上的标题由调用方自己放 */
  legend: string
  value: V
  options: readonly SegmentOption<V>[]
  onChange: (value: V) => void
  className?: string
}

/** 原生 radio 做底:方向键切换、读屏「第几项共几项」都是浏览器白送的;滑块只是视觉 */
export function Segmented<V extends string>({ name, legend, value, options, onChange, className }: SegmentedProps<V>) {
  const index = Math.max(0, options.findIndex((option) => option.value === value))
  return (
    <fieldset className={cn("relative grid rounded-lg bg-muted p-1", className)} style={{ gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` }}>
      <legend className="sr-only">{legend}</legend>
      <span
        aria-hidden
        className="absolute inset-y-1 left-1 rounded-md bg-card shadow-[0_1px_2px_rgb(30_58_46/0.08),0_0_0_1px_rgb(30_58_46/0.04)] transition-transform duration-200 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none"
        style={{ width: `calc((100% - 0.5rem) / ${options.length})`, transform: `translateX(${index * 100}%)` }}
      />
      {options.map((option) => (
        <label
          key={option.value}
          className={cn(
            "relative z-[1] flex h-8 cursor-pointer items-center justify-center rounded-md text-[13px] transition-colors sm:h-7",
            "has-[:focus-visible]:ring-[3px] has-[:focus-visible]:ring-ring/35",
            option.value === value ? "font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
          )}
        >
          <input
            type="radio"
            className="sr-only"
            name={name}
            value={option.value}
            checked={option.value === value}
            onChange={() => onChange(option.value)}
          />
          {option.label}
        </label>
      ))}
    </fieldset>
  )
}

// ------------------------------------------------------------------ 复制

export interface CopyButtonProps {
  text: string
  /** 读屏与悬停提示用的完整说法,如「复制修复命令」 */
  label: string
  /** 显示在图标旁的短字;不给则只有图标 */
  caption?: string
  className?: string
}

export function CopyButton({ text, label, caption, className }: CopyButtonProps) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle")
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setState("copied")
    } catch {
      // 非安全上下文(http + 非 localhost)拿不到剪贴板:明确告诉用户改手动选中,不静默失败
      setState("failed")
    }
    window.setTimeout(() => setState("idle"), COPIED_FLASH_MS)
  }
  const status = state === "copied" ? "已复制" : state === "failed" ? "无法自动复制,请手动选中" : ""
  return (
    <button
      type="button"
      title={label}
      aria-label={caption ? undefined : label}
      onClick={() => void copy()}
      className={cn(
        "inline-flex h-10 min-w-10 shrink-0 items-center justify-center gap-1 rounded-md px-2 text-[12px] text-muted-foreground transition-colors sm:h-7 sm:min-w-7",
        "hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35",
        className,
      )}
    >
      {state === "copied" ? (
        <Check aria-hidden className="anim-node-pop size-3.5 text-grow-ink" />
      ) : (
        <Copy aria-hidden className="size-3.5" />
      )}
      {caption && <span>{state === "copied" ? "已复制" : caption}</span>}
      <span role="status" className="sr-only">
        {status}
      </span>
      {state === "failed" && <span className="text-destructive">请手动选中</span>}
    </button>
  )
}

// ------------------------------------------------------------------ 提示条

export type NoticeTone = "info" | "warn" | "bad"

const NOTICE_CLASS: Record<NoticeTone, string> = {
  info: "bg-muted/70 text-muted-foreground",
  warn: "bg-accent/15 text-accent-foreground",
  bad: "bg-destructive/[0.08] text-destructive",
}

const NOTICE_ICON = { info: Info, warn: TriangleAlert, bad: CircleAlert } as const

export interface NoticeProps {
  tone: NoticeTone
  children: ReactNode
  className?: string
}

export function Notice({ tone, children, className }: NoticeProps) {
  const Icon = NOTICE_ICON[tone]
  return (
    <div role={tone === "bad" ? "alert" : undefined} className={cn("flex items-start gap-2 rounded-md px-3 py-2 text-[12px] leading-relaxed", NOTICE_CLASS[tone], className)}>
      <Icon aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <div className="min-w-0">{children}</div>
    </div>
  )
}

// ------------------------------------------------------------------ 对话框分区

export interface SheetPartProps {
  children: ReactNode
  className?: string
}

/** 可滚动的内容区:对话框高度固定上限,只滚这一块,标题与操作栏始终可见 */
export function SheetBody({ children, className }: SheetPartProps) {
  return <div className={cn("min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-5 sm:px-5", className)}>{children}</div>
}

/** 底部操作栏:手机上按钮纵向铺满、主按钮在拇指最好够到的最下方;桌面横排靠右 */
export function SheetFooter({ children, className }: SheetPartProps) {
  return (
    <div
      className={cn(
        "shrink-0 border-t border-border bg-card px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-5",
        className,
      )}
    >
      {children}
    </div>
  )
}

/** 操作按钮行:手机上次要按钮两两并排、主按钮独占最后一行;桌面一行靠右。
 *  按钮自己用 ACTION_SPLIT / ACTION_FULL 声明手机上的宽度。 */
export function ActionRow({ children, className }: SheetPartProps) {
  return <div className={cn("flex flex-wrap gap-2 sm:flex-nowrap sm:items-center sm:justify-end", className)}>{children}</div>
}

export const ACTION_SPLIT = "min-w-0 flex-1 basis-[calc(50%-0.25rem)] sm:flex-none sm:basis-auto"
export const ACTION_FULL = "w-full basis-full sm:w-auto sm:basis-auto"
