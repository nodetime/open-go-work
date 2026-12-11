/** 新建项目卡片(2026-11-23 v2:弹层 review 重做)。
 *  - 弹层内真 tab 切换(手动创建 | Git 导入),替代两卡片堆叠
 *  - 表单竖排(label 上/输入下/主钮右下独占行),统一两 tab 节奏
 *  - 遮罩加 backdrop-blur 聚焦;PC 居中卡,移动端贴底上拉
 *  - 左栏一级动作 tab「＋ 新建项目」复用 NewProjectDialog(App 层)
 *  表单逻辑复用 pages/projects/shared 的 hooks(逻辑零变化,只重排 UI)。 */
import { useState } from "react"
import { FolderPlus, GitBranch, Plus, X } from "lucide-react"
import { useGitImportForm, useMachineChoices, useNewProjectForm } from "@/pages/projects/shared"
import { KIND_LABEL } from "@/lib/machines"

type Tab = "manual" | "git"

/** 纯弹层(受控):左栏动作 tab 与树底入口共用。 */
export function NewProjectDialog({
  open,
  onClose,
  senders,
}: {
  open: boolean
  onClose: () => void
  senders: string[]
}) {
  const [tab, setTab] = useState<Tab>("manual")
  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-3 backdrop-blur-[2px] sm:items-center sm:p-6"
      onClick={onClose}
    >
      <div
        className="max-h-[85dvh] w-full max-w-md overflow-y-auto rounded-xl border border-border bg-card shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 pb-3 pt-4">
          <h2 className="text-[15px] font-semibold">新建项目</h2>
          <button
            aria-label="关闭"
            onClick={onClose}
            className="rounded-full p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* tab 胶囊:两个入口二选一 */}
        <div className="mx-5 mb-4 grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
          {(
            [
              ["manual", "手动创建", Plus],
              ["git", "Git 导入", GitBranch],
            ] as const
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={
                "flex items-center justify-center gap-1.5 rounded-md py-1.5 text-[13px] transition-colors " +
                (tab === key
                  ? "bg-background font-medium text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground")
              }
            >
              <Icon className="size-3.5" strokeWidth={1.75} />
              {label}
            </button>
          ))}
        </div>

        <div className="px-5 pb-5">
          {tab === "manual" ? (
            <ManualForm senders={senders} onDone={onClose} />
          ) : (
            <GitForm onDone={onClose} />
          )}
        </div>

        <p className="border-t border-dashed border-border px-5 py-2.5 text-center text-[10px] text-muted-foreground/60">
          创建后项目会自动出现在左侧项目树
        </p>
      </div>
    </div>
  )
}

/** 手动创建(e021 双名):英文名必填 + 中文名可选 + sender 可选。
 *  远端项目路径自动拼:选中机器后用 <work_dirs[0]>/<slug> 实时预填。 */
function ManualForm({ senders, onDone }: { senders: string[]; onDone: () => void }) {
  const machines = useMachineChoices()
  const f = useNewProjectForm(senders, onDone, machines)
  const workRoot = machines.find((m) => m.id === f.machineId)?.work_dirs?.[0]
  return (
    <div className="space-y-3.5">
      <label className="block space-y-1.5 text-xs text-muted-foreground">
        英文项目名称 <span className="text-destructive">*</span>
        <input
          className="h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[13px] outline-none focus:border-primary/50"
          placeholder="如 my-shop(小写字母/数字/连字符)"
          value={f.slug}
          onChange={(e) => f.setSlug(e.target.value)}
        />
      </label>
      <label className="block space-y-1.5 text-xs text-muted-foreground">
        项目名称
        <input
          className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-[13px] outline-none focus:border-primary/50"
          placeholder={f.slug.trim() ? `可中文,缺省 pro-${f.slug.trim().toLowerCase()}` : "可中文,最多 30 字符"}
          value={f.name}
          onChange={(e) => f.setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && f.submit()}
        />
      </label>
      <label className="block space-y-1.5 text-xs text-muted-foreground">
        微信回信地址 sender
        <span className="block text-[10px] text-muted-foreground/60">可选:填了则该项目经该微信发消息</span>
        {senders.length > 1 || !senders[0] ? (
          <input
            className="h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[12px] outline-none focus:border-primary/50"
            placeholder="留空 = 归属当前登录账号"
            value={f.sender}
            onChange={(e) => f.setSender(e.target.value)}
          />
        ) : (
          <span className="block break-all rounded-md bg-muted px-2.5 py-2 font-mono text-[11px] text-foreground/70">
            {f.sender}
          </span>
        )}
      </label>
      {machines.length > 0 && (
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          归属机器
          <select
            aria-label="归属机器"
            className="h-9 w-full rounded-md border border-input bg-background px-2 text-[13px] text-foreground outline-none focus:border-primary/50"
            value={f.machineId}
            onChange={(e) => f.setMachineId(e.target.value)}
          >
            {machines.map((m) => (
              <option key={m.id} value={m.id} disabled={m.availability === "readonly"}>
                {m.name}({KIND_LABEL[m.kind]}
                {m.availability === "readonly" ? ",当前不可用" : ""})
              </option>
            ))}
          </select>
        </label>
      )}
      {f.onNode ? (
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          机器上的工作目录{workRoot ? "(已自动拼,可改)" : "(绝对路径)"}
          <input
            className="h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[12px] text-foreground outline-none focus:border-primary/50"
            placeholder={workRoot ? `${workRoot}/${f.slug.trim().toLowerCase() || "项目英文名"}` : "如 /home/dev/work/shop"}
            value={f.cwd}
            onChange={(e) => f.editCwd(e.target.value)}
          />
          <span className="block text-[11px] text-muted-foreground/80">
            {workRoot
              ? `将创建在 ${workRoot}/ 下;目录不存在会自动创建(需机器在线)`
              : "该机器尚未上报工作目录,先在节点端配置 work_dirs 再建远端项目"}
          </span>
        </label>
      ) : (
        <p className="flex items-center gap-1.5 rounded-md bg-muted/60 px-2.5 py-2 text-[11px] leading-relaxed text-muted-foreground">
          <FolderPlus className="size-3.5 shrink-0" strokeWidth={1.75} />
          工作区文件夹:创建时自动分配在服务器 data/work/ 下,暂不开放自定义位置
        </p>
      )}
      {f.msg && <p className="text-[11px] text-destructive">{f.msg}</p>}
      <div className="flex justify-end pt-1">
        <button
          onClick={f.submit}
          className="flex h-9 items-center gap-1.5 rounded-md bg-primary px-4 text-[13px] font-medium text-primary-foreground transition-opacity hover:opacity-90"
        >
          <Plus className="size-3.5" strokeWidth={2} /> 创建项目
        </button>
      </div>
    </div>
  )
}

/** Git 导入:竖排表单(远端/项目名/分支),导入钮右下独占行。 */
function GitForm({ onDone }: { onDone: () => void }) {
  const f = useGitImportForm(onDone)
  return (
    <div className="space-y-3.5">
      <label className="block space-y-1.5 text-xs text-muted-foreground">
        Git 远端地址
        <input
          className="h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[12px] outline-none focus:border-primary/50"
          placeholder="https://github.com/u/repo"
          value={f.url}
          onChange={(e) => f.setUrl(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && !f.busy && f.doImport()}
          disabled={f.busy}
        />
      </label>
      <div className="grid grid-cols-[1fr_130px] gap-3">
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          项目名
          <input
            className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-[13px] outline-none focus:border-primary/50"
            placeholder="缺省用仓库名"
            value={f.name}
            onChange={(e) => f.setName(e.target.value)}
            disabled={f.busy}
          />
        </label>
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          分支
          <input
            className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-[13px] outline-none focus:border-primary/50"
            placeholder="默认"
            value={f.branch}
            onChange={(e) => f.setBranch(e.target.value)}
            disabled={f.busy}
          />
        </label>
      </div>
      {f.msg && <p className="text-[11px] text-destructive">{f.msg}</p>}
      <p className="flex items-center gap-1.5 rounded-md bg-muted/60 px-2.5 py-2 text-[11px] leading-relaxed text-muted-foreground">
        <FolderPlus className="size-3.5 shrink-0" strokeWidth={1.75} />
        工作区文件夹:即该 Git 仓库本身(克隆到服务器),暂不开放自定义位置
      </p>
      <div className="flex justify-end pt-1">
        <button
          onClick={f.doImport}
          disabled={f.busy}
          className="flex h-9 items-center gap-1.5 rounded-md bg-primary px-4 text-[13px] font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          <GitBranch className="size-3.5" strokeWidth={2} />
          {f.busy ? "拉取中…" : "从 Git 导入"}
        </button>
      </div>
    </div>
  )
}

/** 树底/抽屉入口(自带触发钮 + 弹层)。 */
export function NewProjectCard({
  senders,
  variant = "sidebar",
}: {
  senders: string[]
  variant?: "sidebar" | "sheet"
}) {
  const [open, setOpen] = useState(false)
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
        <FolderPlus className="size-4 shrink-0" strokeWidth={1.75} />
        新建项目
      </button>
      <NewProjectDialog open={open} onClose={() => setOpen(false)} senders={senders} />
    </>
  )
}
