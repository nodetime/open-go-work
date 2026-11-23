/** 新建项目卡片(2026-11-23:入口与表单都做成卡片式大点击区域——
 *  PC 居中弹卡、移动端贴底上拉;替代此前树底窄行展开的小区域)。
 *  表单复用 pages/projects 的 NewProjectForm / GitImportForm(逻辑零变化),
 *  创建成功后自动关卡(项目列表由 App 5s 轮询自刷新)。 */
import { useState } from "react"
import { GitBranch, Plus, X } from "lucide-react"
import { GitImportForm, NewProjectForm } from "@/pages/projects/Desktop"

export function NewProjectCard({
  senders,
  variant = "sidebar",
}: {
  senders: string[]
  /** sidebar=深色左栏里的虚线卡入口;sheet=移动抽屉里的普通卡入口 */
  variant?: "sidebar" | "sheet"
}) {
  const [open, setOpen] = useState(false)
  const done = () => setOpen(false)

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className={
          variant === "sidebar"
            ? "flex w-full items-center gap-2 rounded-lg border border-dashed border-sidebar-active px-3 py-2.5 text-left text-[12.5px] text-sidebar-muted transition-colors hover:border-primary/50 hover:text-sidebar-foreground"
            : "flex w-full items-center gap-2 rounded-lg border border-dashed border-border px-3 py-3 text-left text-[13px] text-muted-foreground transition-colors hover:border-primary/50 hover:text-foreground"
        }
      >
        <Plus className="size-4 shrink-0" strokeWidth={2} />
        新建项目
      </button>

      {open && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-3 sm:items-center sm:p-6"
          onClick={done}
        >
          <div
            className="max-h-[85dvh] w-full max-w-lg space-y-4 overflow-y-auto rounded-xl border border-border bg-card p-4 shadow-2xl sm:p-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">新建项目</h2>
              <button
                aria-label="关闭"
                onClick={done}
                className="rounded p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <X className="size-4" />
              </button>
            </div>

            <section>
              <h3 className="mb-2 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Plus className="size-3.5" /> 手动创建
              </h3>
              <NewProjectForm senders={senders} onDone={done} />
            </section>

            <div className="border-t border-dashed border-border" />

            <section>
              <h3 className="mb-2 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <GitBranch className="size-3.5" /> 从 Git 导入
              </h3>
              <GitImportForm onDone={done} />
            </section>

            <p className="text-right text-[10px] text-muted-foreground/60">
              创建后项目会自动出现在左侧项目树
            </p>
          </div>
        </div>
      )}
    </>
  )
}
