/** 机器标签的三个呈现:行内小标签、列表顶部的筛选条、详情里的编辑区。
 *  规则(校验、收集、筛选)在 lib/machineTags.ts;这里只做呈现与交互。 */
import { useState } from "react"
import { Plus, X } from "lucide-react"
import { NeedKeyError } from "@/lib/api"
import { parseTagInput, visibleTags, type TagOption } from "@/lib/machineTags"
import { setMachineTags } from "@/lib/machinesApi"
import { cn } from "@/lib/utils"

/** 行内最多放几个标签,其余折成「+n」。 */
const ROW_TAG_LIMIT = 3

const CHIP_BASE = "inline-flex max-w-full items-center gap-1 rounded-full px-2 py-0.5 text-[11px] leading-4"
const USER_CHIP = "bg-primary/12 text-foreground"
// 系统标签只读、自动生成:用更淡的灰底与虚线边,一眼能和用户标签区分
const SYSTEM_CHIP = "border border-dashed border-border text-muted-foreground"

export function TagChip({ tag, system = false }: { tag: string; system?: boolean }) {
  return <span className={cn(CHIP_BASE, system ? SYSTEM_CHIP : USER_CHIP)}>{tag}</span>
}

/** 列表行里的标签:只展示用户标签(系统标签太多会喧宾夺主),超出折叠。 */
export function RowTags({ tags }: { tags: readonly string[] | undefined }) {
  const { shown, hidden } = visibleTags(tags ?? [], ROW_TAG_LIMIT)
  if (shown.length === 0) return null
  return (
    <span className="mt-1 flex flex-wrap items-center gap-1">
      {shown.map((tag) => (
        <TagChip key={tag} tag={tag} />
      ))}
      {hidden > 0 && <span className="text-[11px] text-muted-foreground">+{hidden}</span>}
    </span>
  )
}

export interface TagFilterBarProps {
  options: readonly TagOption[]
  selected: readonly string[]
  onToggle: (tag: string) => void
  onClear: () => void
}

/** 列表顶部的筛选条:点选多个标签取交集;没有任何标签时不占位。 */
export function TagFilterBar({ options, selected, onToggle, onClear }: TagFilterBarProps) {
  if (options.length === 0) return null
  return (
    <div role="group" aria-label="按标签筛选" className="flex flex-wrap items-center gap-1.5">
      {options.map((option) => {
        const on = selected.includes(option.tag)
        return (
          <button
            key={option.tag}
            type="button"
            aria-pressed={on}
            onClick={() => onToggle(option.tag)}
            className={cn(
              CHIP_BASE,
              "h-7 cursor-pointer px-2.5 transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary",
              on
                ? "bg-primary text-primary-foreground"
                : option.system
                  ? "border border-dashed border-border text-muted-foreground hover:bg-muted"
                  : "bg-primary/12 text-foreground hover:bg-primary/20",
            )}
          >
            {option.tag}
            <span className={cn("tabular-nums", on ? "opacity-80" : "text-muted-foreground")}>{option.count}</span>
          </button>
        )
      })}
      {selected.length > 0 && (
        <button
          type="button"
          onClick={onClear}
          className="h-7 px-1.5 text-[12px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
        >
          清除筛选
        </button>
      )}
    </div>
  )
}

export interface TagEditorProps {
  machineId: string
  tags: readonly string[]
  systemTags: readonly string[]
  /** 吊销的机器只读 */
  readOnly: boolean
  /** 保存成功后让页面重新拉取 */
  onChanged: () => void
}

function errorText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback
}

/** 详情里的标签编辑:系统标签只读,用户标签可增删,输入框内联校验,保存即生效。 */
export function TagEditor({ machineId, tags, systemTags, readOnly, onChanged }: TagEditorProps) {
  const [draft, setDraft] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  async function save(next: string[]) {
    setBusy(true)
    setError("")
    try {
      await setMachineTags(machineId, next)
      onChanged()
    } catch (e) {
      if (!(e instanceof NeedKeyError)) setError(errorText(e, "保存标签失败"))
    } finally {
      setBusy(false)
    }
  }

  async function add() {
    const parsed = parseTagInput(draft, tags, systemTags)
    if (!parsed.ok) return setError(parsed.error)
    setDraft("")
    await save([...tags, parsed.tag])
  }

  return (
    <section className="space-y-2">
      <h3 className="text-[13px] font-medium text-muted-foreground">标签</h3>
      <div className="flex flex-wrap items-center gap-1.5">
        {systemTags.map((tag) => (
          <TagChip key={`system:${tag}`} tag={tag} system />
        ))}
        {tags.map((tag) => (
          <span key={tag} className={cn(CHIP_BASE, USER_CHIP, !readOnly && "pr-1")}>
            {tag}
            {!readOnly && (
              <button
                type="button"
                aria-label={`移除标签 ${tag}`}
                disabled={busy}
                onClick={() => void save(tags.filter((t) => t !== tag))}
                className="grid size-4 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-foreground/10 hover:text-foreground disabled:opacity-50"
              >
                <X className="size-3" />
              </button>
            )}
          </span>
        ))}
        {tags.length === 0 && systemTags.length === 0 && (
          <span className="text-[12px] text-muted-foreground">暂无标签</span>
        )}
      </div>
      {!readOnly && (
        <div className="space-y-1">
          <div className="flex items-center gap-1.5">
            <input
              aria-label="新标签"
              aria-invalid={error !== ""}
              className="h-8 w-40 rounded-md border border-input bg-background px-2 font-mono text-[12px] outline-none focus:border-primary/50"
              placeholder="添加标签,如 gpu"
              value={draft}
              disabled={busy}
              onChange={(e) => {
                setDraft(e.target.value)
                setError("")
              }}
              onKeyDown={(e) => e.key === "Enter" && !busy && void add()}
            />
            <button
              type="button"
              disabled={busy || draft.trim() === ""}
              onClick={() => void add()}
              className="flex h-8 items-center gap-1 rounded-md border border-border px-2.5 text-xs transition-colors hover:bg-muted disabled:opacity-50"
            >
              <Plus className="size-3" /> 添加
            </button>
          </div>
          {error && (
            <p role="alert" className="text-[11px] text-destructive">
              {error}
            </p>
          )}
        </div>
      )}
      {readOnly && <p className="text-[11px] text-muted-foreground">已吊销的机器标签只读。</p>}
    </section>
  )
}
