import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { fetchMessages, type MessageRecord } from "@/lib/api"
import { importProject } from "@/lib/gitApi"
import { deleteProject } from "@/lib/projectsApi"
import {
  fetchProjectPacks,
  grantPackToProject,
  revokePackFromProject,
  type SkillPack,
} from "@/lib/packsApi"
import {
  createProject,
  fetchPlanDir,
  savePlanDir,
  selectProject,
  type Project,
} from "@/lib/projectsApi"
import { fetchUsage, fmtTokens, type UsageRow } from "@/lib/usageApi"
import { cn } from "@/lib/utils"
import { Pencil, Plus, Trash2, X } from "lucide-react"

/** 项目:左列切换 + 右侧详情(技能包配置 + 项目流水)。 */
export function ProjectsPage({
  projects,
  selected,
  onSelect,
  onChanged,
}: {
  projects: Project[]
  selected: number | null
  onSelect: (id: number | null) => void
  onChanged: () => void
}) {
  const [creating, setCreating] = useState(false)
  const current = projects.find((p) => p.id === selected) ?? null

  return (
    <div className="space-y-6">
      <header className="flex items-center justify-between border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">项目</h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            每个项目一个独立工作区,微信里用 #项目名 直达
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="rounded-full"
          onClick={() => setCreating((v) => !v)}
        >
          <Plus className="size-3.5" /> 新建项目
        </Button>
      </header>

      {creating && (
        <div className="space-y-2">
        <NewProjectForm
          senders={[...new Set(projects.map((p) => p.sender))]}
          onDone={() => {
            setCreating(false)
            onChanged()
          }}
        />
        <GitImportForm
          onDone={() => {
            setCreating(false)
            onChanged()
          }}
        />
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[240px_1fr]">
        <nav className="space-y-0.5">
          {projects.map((p) => (
            <button
              key={p.id}
              onClick={() => onSelect(p.id)}
              className={cn(
                "flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors",
                selected === p.id
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-foreground/75 hover:bg-muted/60 active:bg-muted"
              )}
            >
              <span
                className={cn(
                  "size-1.5 shrink-0 rounded-full",
                  p.current ? "bg-primary" : p.has_session ? "bg-primary/40" : "bg-border"
                )}
              />
              <span className="truncate">{p.name}</span>
            </button>
          ))}
          {projects.length === 0 && (
            <p className="px-3 py-6 text-center text-xs text-muted-foreground">
              还没有项目
            </p>
          )}
        </nav>

        {current ? (
          <ProjectDetail project={current} onChanged={onChanged} />
        ) : (
          <div className="rounded-lg border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
            选择左侧项目查看详情
          </div>
        )}
      </div>
    </div>
  )
}

function NewProjectForm({
  senders,
  onDone,
}: {
  senders: string[]
  onDone: () => void
}) {
  const [sender, setSender] = useState(senders[0] ?? "")
  const [name, setName] = useState("")
  const [msg, setMsg] = useState("")

  async function create() {
    if (!sender.trim() || !name.trim()) {
      setMsg("联系人发送者与项目名都要填")
      return
    }
    try {
      await createProject(sender.trim(), name.trim())
      onDone()
    } catch (e) {
      setMsg(e instanceof Error ? `创建失败:${e.message}` : "创建失败")
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-card p-3">
      {senders.length > 1 || !senders[0] ? (
        <Input
          className="h-8 w-56 text-xs"
          placeholder="联系人 sender"
          value={sender}
          onChange={(e) => setSender(e.target.value)}
        />
      ) : (
        <span className="text-xs text-muted-foreground">{sender.slice(0, 16)}…</span>
      )}
      <Input
        className="h-8 w-44 text-xs"
        placeholder="项目名(如 店铺运营)"
        value={name}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && create()}
      />
      <Button size="sm" className="h-8" onClick={create}>
        创建
      </Button>
      {msg && <span className="text-xs text-muted-foreground">{msg}</span>}
    </div>
  )
}

/** 从 git 远端导入建项目(clone 到工作区,项目即仓库根)——Codex 环境
 * 接 GitHub 的自助版:贴 URL 即得可干活仓库,私仓凭据走本机 git 配置。 */
function GitImportForm({ onDone }: { onDone: () => void }) {
  const [url, setUrl] = useState("")
  const [name, setName] = useState("")
  const [branch, setBranch] = useState("")
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")

  async function doImport() {
    if (!url.trim()) return setMsg("仓库地址必填(https:// 或 git@)")
    setBusy(true)
    setMsg("拉取中,大仓库可能要一两分钟…")
    try {
      const r = await importProject({
        url: url.trim(),
        name: name.trim() || undefined,
        branch: branch.trim() || undefined,
      })
      setMsg(`已导入「${r.project.name}」@ ${r.project.branch}`)
      setTimeout(onDone, 600)
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "导入失败")
      setBusy(false)
      return
    }
    setBusy(false)
  }

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-card p-3">
      <Input
        className="h-8 min-w-64 flex-1 text-xs"
        placeholder="git 远端地址(https://github.com/u/repo)"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && !busy && doImport()}
        disabled={busy}
      />
      <Input
        className="h-8 w-36 text-xs"
        placeholder="项目名(缺省仓库名)"
        value={name}
        onChange={(e) => setName(e.target.value)}
        disabled={busy}
      />
      <Input
        className="h-8 w-28 text-xs"
        placeholder="分支(默认)"
        value={branch}
        onChange={(e) => setBranch(e.target.value)}
        disabled={busy}
      />
      <Button size="sm" className="h-8" onClick={doImport} disabled={busy}>
        {busy ? "拉取中…" : "从 Git 导入"}
      </Button>
      {msg && <span className="text-xs text-muted-foreground">{msg}</span>}
    </div>
  )
}

function ProjectDetail({
  project,
  onChanged,
}: {
  project: Project
  onChanged: () => void
}) {
  const [packs, setPacks] = useState<SkillPack[]>([])
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [delMsg, setDelMsg] = useState("")
  // 项目级 CC 计划目录(plansDirectory):空=用全局 fallback;铅笔进编辑
  const [planDir, setPlanDir] = useState("")
  const [planFallback, setPlanFallback] = useState("")
  const [planEditing, setPlanEditing] = useState(false)
  const [planDraft, setPlanDraft] = useState("")
  const [planMsg, setPlanMsg] = useState("")

  async function del() {
    if (
      !window.confirm(
        `删除项目「${project.name}」?\n全部会话、消息记录与工作区文件(含 repos 里的 git 仓库)将永久删除,不可恢复。`)
    )
      return
    setDelMsg("删除中…")
    try {
      await deleteProject(project.id)
      onChanged() // 列表刷新后 current 失效自动回到占位
    } catch (e) {
      setDelMsg(e instanceof Error ? e.message : "删除失败") // 409 原因上屏
    }
  }

  async function savePlan() {
    try {
      await savePlanDir(project.id, planDraft.trim())
      setPlanEditing(false)
      setPlanMsg("")
      load()
    } catch (e) {
      setPlanMsg(e instanceof Error ? e.message : "保存失败") // 422 原因上屏
    }
  }

  const load = useCallback(() => {
    fetchProjectPacks(project.id).then(setPacks).catch(() => {})
    fetchMessages(undefined, project.id).then(setRecords).catch(() => {})
    fetchPlanDir(project.id)
      .then((r) => {
        setPlanDir(r.plan_dir)
        setPlanFallback(r.fallback)
      })
      .catch(() => {})
  }, [project.id])

  useEffect(load, [load])

  // Token 消耗:项目详情卡一列(hover 看输入/输出/缓存明细)
  const [usage, setUsage] = useState<UsageRow | null>(null)
  useEffect(() => {
    let alive = true
    fetchUsage()
      .then((r) => {
        if (alive) setUsage(r.projects.find((x) => x.project_id === project.id) ?? null)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [project.id])

  async function toggle(pack: SkillPack) {
    const owned = packs.some((p) => p.name === pack.name)
    try {
      if (owned) await revokePackFromProject(project.id, pack.name)
      else await grantPackToProject(project.id, pack.name, false)
      load()
    } catch {
      /* 401 由全局轮询兜底 */
    }
  }

  return (
    <div className="space-y-6">
      <section className="rounded-lg border border-border bg-card p-4">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-lg font-semibold">{project.name}</h2>
          {project.current && (
            <span className="rounded-sm bg-primary/10 px-2 py-0.5 text-[11px] text-primary">
              当前项目
            </span>
          )}
          {!project.current && (
            <Button
              size="sm"
              variant="outline"
              className="ml-auto h-7 text-xs"
              onClick={async () => {
                await selectProject(project.id, project.sender)
                onChanged()
              }}
            >
              设为当前
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            className={cn("h-7 text-xs text-destructive hover:border-destructive/50", project.current ? "ml-auto" : "")}
            title="删除项目(硬删,不可恢复)"
            onClick={() => void del()}
          >
            <Trash2 className="size-3.5" strokeWidth={1.75} />
            删除
          </Button>
          {delMsg && <span className="text-xs text-muted-foreground">{delMsg}</span>}
        </div>
        <dl className="mt-3 grid gap-x-6 gap-y-1 text-[12px] sm:grid-cols-2">
          <div className="flex gap-2">
            <dt className="text-muted-foreground">工作区</dt>
            <dd className="truncate font-mono text-[11px]">{project.cwd}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">执行器</dt>
            <dd className="font-mono text-[11px]">{project.executor}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">联系人</dt>
            <dd className="truncate font-mono text-[11px]">{project.sender}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">计划目录</dt>
            <dd className="flex min-w-0 items-center gap-1.5 font-mono text-[11px]">
              {planEditing ? (
                <>
                  <Input
                    className="h-6 w-40 text-[11px]"
                    placeholder={planFallback}
                    value={planDraft}
                    onChange={(e) => setPlanDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void savePlan()
                      if (e.key === "Escape") setPlanEditing(false)
                    }}
                  />
                  <Button size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void savePlan()}>
                    保存
                  </Button>
                </>
              ) : (
                <>
                  <span className={cn("truncate", !planDir && "text-muted-foreground/70")}>
                    {planDir || `默认 ${planFallback}`}
                  </span>
                  <button
                    className="shrink-0 opacity-50 transition-opacity hover:opacity-100"
                    title="改计划目录(相对项目根;留空=回退全局默认)"
                    onClick={() => {
                      setPlanDraft(planDir)
                      setPlanMsg("")
                      setPlanEditing(true)
                    }}
                  >
                    <Pencil className="size-3" strokeWidth={1.75} />
                  </button>
                </>
              )}
              {planMsg && <span className="shrink-0 font-sans text-[10px] text-destructive">{planMsg}</span>}
            </dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">状态</dt>
            <dd>{project.has_session ? "会话进行中" : "无会话"}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">Token 消耗</dt>
            <dd
              className="tabular-nums"
              title={usage ? `请求 ${usage.requests} 次\n输入 ${usage.input_tokens.toLocaleString()}\n输出 ${usage.output_tokens.toLocaleString()}\n缓存读 ${usage.cache_read.toLocaleString()}` : undefined}
            >
              {usage
                ? `${fmtTokens(usage.total)}(${usage.requests} 次)`
                : "—"}
            </dd>
          </div>
        </dl>
      </section>

      <section>
        <h3 className="mb-2.5 text-sm font-medium text-muted-foreground">
          技能包 <span className="ml-1 text-[11px] font-normal">点击开关该项目挂载</span>
        </h3>
        {packs.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            尚未开通技能包,到「技能包」页浏览目录
          </p>
        ) : (
          <div className="divide-y divide-border rounded-lg border border-border bg-card">
            {packs.map((p) => (
              <div key={p.name} className="flex items-center gap-3 px-4 py-2.5">
                <div className="min-w-0">
                  <div className="text-sm">{p.title}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {p.keywords.join(" / ")}
                  </div>
                </div>
                <button
                  onClick={() => toggle(p)}
                  className="ml-auto rounded-sm border border-border px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:border-destructive/40 hover:text-destructive"
                >
                  <X className="mr-0.5 inline size-3" />
                  移除
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <h3 className="mb-2.5 text-sm font-medium text-muted-foreground">项目流水</h3>
        {records.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            该项目还没有消息
          </p>
        ) : (
          <div className="divide-y divide-border rounded-lg border border-border bg-card">
            {records.slice(0, 12).map((m) => (
              <div key={m.record_id} className="px-4 py-2.5">
                <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                  <span className={m.direction === "in" ? "text-primary" : ""}>
                    {m.direction === "in" ? "入站" : "出站"}
                  </span>
                  <span className="tabular-nums">#{m.record_id}</span>
                  {m.status === "failed" && <span className="text-destructive">失败</span>}
                  <span className="ml-auto tabular-nums">
                    {m.created_at &&
                      new Date(m.created_at).toLocaleString("zh-CN", { hour12: false })}
                  </span>
                </div>
                <p className="mt-1 line-clamp-2 whitespace-pre-wrap break-words text-sm text-foreground/85">
                  {m.text}
                </p>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
