import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import type { Project } from "@/lib/projectsApi"
import { fmtTokens } from "@/lib/usageApi"
import { MachineBadge } from "@/components/MachineBadge"
import { ProjectTerminalButton } from "./ProjectTerminal"
import { projectLock, REMOTE_UNSUPPORTED_TEXT } from "@/lib/machines"
import { cn } from "@/lib/utils"
import { FileClock, Pencil, Plus, Trash2, X } from "lucide-react"
import {
  useGitImportForm,
  useNewProjectForm,
  useProjectDetail,
  useProjectsPage,
  type ProjectsPageProps,
} from "./shared"

/** 项目页·桌面版:左列切换 + 右侧详情(技能包配置 + 项目流水)。
 *  逻辑全在 shared,此处只做渲染。 */
export function ProjectsDesktop({ projects, selected, onSelect, onChanged }: ProjectsPageProps) {
  const { current, senders, creating, toggleCreating, closeCreating } = useProjectsPage(
    projects,
    selected,
  )

  return (
    <div className="space-y-6">
      <header className="flex items-center justify-between border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">项目</h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            每个项目一个独立工作区,聊天里用 #项目名 直达
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="rounded-full"
          onClick={toggleCreating}
        >
          <Plus className="size-3.5" /> 新建项目
        </Button>
      </header>

      {creating && (
        <div className="space-y-2">
          <NewProjectForm
            senders={senders}
            onDone={() => {
              closeCreating()
              onChanged()
            }}
          />
          <GitImportForm
            onDone={() => {
              closeCreating()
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

export function NewProjectForm({
  senders,
  onDone,
}: {
  senders: string[]
  onDone: () => void
}) {
  const f = useNewProjectForm(senders, onDone)

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-card p-3">
      {senders.length > 1 || !senders[0] ? (
        <Input
          className="h-8 w-56 text-xs"
          placeholder="联系人 sender"
          value={f.sender}
          onChange={(e) => f.setSender(e.target.value)}
        />
      ) : (
        <span className="text-xs text-muted-foreground">{f.sender.slice(0, 16)}…</span>
      )}
      <Input
        className="h-8 w-44 text-xs"
        placeholder="项目名(如 店铺运营)"
        value={f.name}
        onChange={(e) => f.setName(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && f.submit()}
      />
      <Button size="sm" className="h-8" onClick={f.submit}>
        创建
      </Button>
      {f.msg && <span className="text-xs text-muted-foreground">{f.msg}</span>}
    </div>
  )
}

/** 从 git 远端导入建项目(clone 到工作区,项目即仓库根)。 */
export function GitImportForm({ onDone }: { onDone: () => void }) {
  const f = useGitImportForm(onDone)

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-card p-3">
      <Input
        className="h-8 min-w-64 flex-1 text-xs"
        placeholder="git 远端地址(https://github.com/u/repo)"
        value={f.url}
        onChange={(e) => f.setUrl(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && !f.busy && f.doImport()}
        disabled={f.busy}
      />
      <Input
        className="h-8 w-36 text-xs"
        placeholder="项目名(缺省仓库名)"
        value={f.name}
        onChange={(e) => f.setName(e.target.value)}
        disabled={f.busy}
      />
      <Input
        className="h-8 w-28 text-xs"
        placeholder="分支(默认)"
        value={f.branch}
        onChange={(e) => f.setBranch(e.target.value)}
        disabled={f.busy}
      />
      <Button size="sm" className="h-8" onClick={f.doImport} disabled={f.busy}>
        {f.busy ? "拉取中…" : "从 Git 导入"}
      </Button>
      {f.msg && <span className="text-xs text-muted-foreground">{f.msg}</span>}
    </div>
  )
}

export function ProjectDetail({
  project,
  onChanged,
}: {
  project: Project
  onChanged: () => void
}) {
  const d = useProjectDetail(project, onChanged)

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
          <ProjectTerminalButton project={project} className="ml-auto h-7 text-xs" />
          <Button
            size="sm"
            variant="outline"
            className="h-7 text-xs"
            title="按当前模板重写 AGENTS.md 并补齐三流目录"
            onClick={() => void d.reseed()}
          >
            <FileClock className="size-3.5" strokeWidth={1.75} />
            刷新模板
          </Button>
          {d.seedMsg && <span className="text-xs text-muted-foreground">{d.seedMsg}</span>}
          {!project.current && (
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              onClick={() => void d.setAsCurrent()}
            >
              设为当前
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            className="h-7 text-xs text-destructive hover:border-destructive/50"
            title="删除项目(硬删,不可恢复)"
            onClick={() => void d.del()}
          >
            <Trash2 className="size-3.5" strokeWidth={1.75} />
            删除
          </Button>
          {d.delMsg && <span className="text-xs text-muted-foreground">{d.delMsg}</span>}
        </div>
        <dl className="mt-3 grid gap-x-6 gap-y-1 text-[12px] sm:grid-cols-2">
          <div className="flex gap-2">
            <dt className="text-muted-foreground">工作区</dt>
            <dd className="truncate font-mono text-[11px]">{project.cwd}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">归属机器</dt>
            <dd className="flex min-w-0 items-center gap-1.5">
              <MachineBadge machine={project.machine} />
              {project.machine?.reason && (
                <span className="truncate text-[11px] text-muted-foreground">{project.machine.reason}</span>
              )}
            </dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">可观测</dt>
            <dd className="flex min-w-0 flex-wrap items-center gap-2">
              {d.obs == null ? (
                <span className="text-muted-foreground/70">检测中…</span>
              ) : !d.obs.available ? (
                <span
                  className="text-muted-foreground/70"
                  title="Langfuse 未部署、已停止或管理账号未配置(server .env 四项);资源紧张时可保持停用"
                >
                  可观测体系暂不可用
                </span>
              ) : (
                <>
                  <button
                    type="button"
                    disabled={d.obsBusy}
                    onClick={() => void d.obsToggle()}
                    className={cn(
                      "rounded-md border px-2 py-0.5 text-[11px] transition-colors disabled:opacity-50",
                      d.obs.enabled
                        ? "border-primary/50 text-primary"
                        : "border-border text-muted-foreground hover:border-primary hover:text-primary",
                    )}
                  >
                    {d.obsBusy ? "处理中…" : d.obs.enabled ? "已开启" : "开启"}
                  </button>
                  {d.obs.enabled && d.obs.url && (
                    <a
                      href={d.obs.url}
                      target="_blank"
                      rel="noreferrer"
                      className="truncate font-mono text-[11px] text-primary hover:underline"
                    >
                      {d.obs.langfuse_project} ↗
                    </a>
                  )}
                  {d.obs.enabled && d.obs.langfuse_project && (
                    <button
                      type="button"
                      disabled={d.obsBusy}
                      onClick={() => {
                        if (window.confirm("删除 Langfuse 观测项目与密钥?数据不可恢复,可重新开启"))
                          void d.obsDelete()
                      }}
                      className="rounded-md border border-destructive/40 px-2 py-0.5 text-[11px] text-destructive transition-colors hover:bg-destructive/10 disabled:opacity-50"
                    >
                      删除
                    </button>
                  )}
                </>
              )}
              {d.obsMsg && (
                <span className="font-sans text-[10px] text-muted-foreground">{d.obsMsg}</span>
              )}
            </dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">联系人</dt>
            <dd className="truncate font-mono text-[11px]">{project.sender}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">计划目录</dt>
            <dd className="flex min-w-0 items-center gap-1.5 font-mono text-[11px]">
              {d.planEditing ? (
                <>
                  <Input
                    className="h-6 w-40 text-[11px]"
                    placeholder={d.planFallback}
                    value={d.planDraft}
                    onChange={(e) => d.setPlanDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void d.savePlan()
                      if (e.key === "Escape") d.cancelPlanEdit()
                    }}
                  />
                  <Button size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void d.savePlan()}>
                    保存
                  </Button>
                </>
              ) : (
                <>
                  <span className={cn("truncate", !d.planDir && "text-muted-foreground/70")}>
                    {d.planDir || `默认 ${d.planFallback}`}
                  </span>
                  <button
                    className="shrink-0 opacity-50 transition-opacity hover:opacity-100"
                    title="改计划目录(相对项目根;留空=回退全局默认)"
                    onClick={d.startPlanEdit}
                  >
                    <Pencil className="size-3" strokeWidth={1.75} />
                  </button>
                </>
              )}
              {d.planMsg && <span className="shrink-0 font-sans text-[10px] text-destructive">{d.planMsg}</span>}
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
              title={projectLock(project.machine).remote ? undefined : d.usage ? `请求 ${d.usage.requests} 次\n输入 ${d.usage.input_tokens.toLocaleString()}\n输出 ${d.usage.output_tokens.toLocaleString()}\n缓存读 ${d.usage.cache_read.toLocaleString()}` : undefined}
            >
              {projectLock(project.machine).remote
                ? REMOTE_UNSUPPORTED_TEXT
                : d.usage
                  ? `${fmtTokens(d.usage.total)}(${d.usage.requests} 次)`
                  : "—"}
            </dd>
          </div>
        </dl>
      </section>

      <section>
        <h3 className="mb-2.5 text-sm font-medium text-muted-foreground">
          技能包 <span className="ml-1 text-[11px] font-normal">点击开关该项目挂载</span>
        </h3>
        {d.packs.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            尚未开通技能包,到「技能包」页浏览目录
          </p>
        ) : (
          <div className="divide-y divide-border rounded-lg border border-border bg-card">
            {d.packs.map((p) => (
              <div key={p.name} className="flex items-center gap-3 px-4 py-2.5">
                <div className="min-w-0">
                  <div className="text-sm">{p.title}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {p.keywords.join(" / ")}
                  </div>
                </div>
                <button
                  onClick={() => d.toggle(p)}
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

      <details className="text-[12px]">
        <summary className="cursor-pointer text-muted-foreground">高级信息</summary>
        <dl className="mt-2 flex gap-2">
          <dt className="text-muted-foreground">执行器</dt>
          <dd className="font-mono text-[11px]">{project.executor}</dd>
        </dl>
      </details>

      <section>
        <h3 className="mb-2.5 text-sm font-medium text-muted-foreground">项目流水</h3>
        {d.records.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            该项目还没有消息
          </p>
        ) : (
          <div className="divide-y divide-border rounded-lg border border-border bg-card">
            {d.records.slice(0, 12).map((m) => (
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
