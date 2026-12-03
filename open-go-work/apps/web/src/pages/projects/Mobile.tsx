import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { TerminalView } from "@/components/TerminalView"
import { SitesCard } from "@/features/site/SitesCard"
import type { Project } from "@/lib/projectsApi"
import { fmtTokens } from "@/lib/usageApi"
import { cn } from "@/lib/utils"
import { ChevronLeft, Pencil, Plus, TerminalSquare, Trash2, X } from "lucide-react"
import {
  useGitImportForm,
  useNewProjectForm,
  useProjectDetail,
  useProjectsPage,
  type ProjectsPageProps,
} from "./shared"

/** 项目页·移动版:列表改卡片纵排,详情改全屏抽屉(点卡片进、返回键回);
 *  触控目标≥40px、长文本 break-all、hover→点按,密度收紧;逻辑全在 shared。 */
export function ProjectsMobile({ projects, selected, onSelect, onChanged }: ProjectsPageProps) {
  const { current, senders, creating, toggleCreating, closeCreating } = useProjectsPage(
    projects,
    selected,
  )

  return (
    <div className="space-y-4">
      <header className="flex items-center justify-between gap-2 border-b border-border pb-3">
        <div className="min-w-0">
          <h1 className="text-lg font-semibold tracking-tight">项目</h1>
          <p className="mt-0.5 text-xs text-muted-foreground">
            每个项目一个独立工作区,#项目名 直达
          </p>
        </div>
        <Button
          variant="outline"
          size="lg"
          className="shrink-0 rounded-full px-4"
          onClick={toggleCreating}
        >
          <Plus className="size-4" /> 新建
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

      {/* 列表:卡片纵排,整卡可点(py-3 两行内容,触控目标远超 40px) */}
      <div className="space-y-2">
        {projects.map((p) => (
          <button
            key={p.id}
            onClick={() => onSelect(p.id)}
            className="flex w-full items-center gap-2.5 rounded-lg border border-border bg-card px-3 py-3 text-left transition-colors active:bg-muted/60"
          >
            <span
              className={cn(
                "size-1.5 shrink-0 rounded-full",
                p.current ? "bg-primary" : p.has_session ? "bg-primary/40" : "bg-border"
              )}
            />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm">{p.name}</div>
              <div className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                {p.sender}
              </div>
            </div>
            {p.current && (
              <span className="shrink-0 rounded-sm bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary">
                当前
              </span>
            )}
          </button>
        ))}
        {projects.length === 0 && (
          <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-xs text-muted-foreground">
            还没有项目,点右上「新建」建一个
          </p>
        )}
      </div>

      {/* 详情:全屏抽屉,盖住底部 tab;返回即清选中 */}
      {current && (
        <div className="fixed inset-0 z-40 flex flex-col bg-background">
          <div className="flex items-center gap-2 border-b border-border px-2 py-1.5 pt-[calc(0.375rem+env(safe-area-inset-top))]">
            <button
              onClick={() => onSelect(null)}
              className="flex h-10 shrink-0 items-center gap-0.5 rounded-lg px-2 text-sm text-muted-foreground transition-colors active:bg-muted"
            >
              <ChevronLeft className="size-4" />
              返回
            </button>
            <span className="min-w-0 flex-1 truncate text-sm font-medium">{current.name}</span>
            {current.current && (
              <span className="shrink-0 rounded-sm bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary">
                当前项目
              </span>
            )}
          </div>
          <div className="flex-1 space-y-4 overflow-y-auto p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))]">
            <ProjectDetailMobile project={current} onChanged={onChanged} />
          </div>
        </div>
      )}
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
  const f = useNewProjectForm(senders, onDone)

  return (
    <div className="space-y-2 rounded-lg border border-border bg-card p-3">
      {senders.length > 1 || !senders[0] ? (
        <Input
          className="h-10 text-[13px]"
          placeholder="联系人 sender"
          value={f.sender}
          onChange={(e) => f.setSender(e.target.value)}
        />
      ) : (
        <p className="text-xs text-muted-foreground">
          联系人 <span className="break-all font-mono">{f.sender}</span>
        </p>
      )}
      <Input
        className="h-10 text-[13px]"
        placeholder="项目名(如 店铺运营)"
        value={f.name}
        onChange={(e) => f.setName(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && f.submit()}
      />
      <Button size="lg" className="w-full" onClick={f.submit}>
        创建项目
      </Button>
      {f.msg && <p className="break-all text-xs text-muted-foreground">{f.msg}</p>}
    </div>
  )
}

/** 从 git 远端导入建项目(clone 到工作区,项目即仓库根)。 */
function GitImportForm({ onDone }: { onDone: () => void }) {
  const f = useGitImportForm(onDone)

  return (
    <div className="space-y-2 rounded-lg border border-border bg-card p-3">
      <Input
        className="h-10 text-[13px]"
        placeholder="git 远端地址(https://github.com/u/repo)"
        value={f.url}
        onChange={(e) => f.setUrl(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && !f.busy && f.doImport()}
        disabled={f.busy}
      />
      <Input
        className="h-10 text-[13px]"
        placeholder="项目名(缺省仓库名)"
        value={f.name}
        onChange={(e) => f.setName(e.target.value)}
        disabled={f.busy}
      />
      <Input
        className="h-10 text-[13px]"
        placeholder="分支(默认)"
        value={f.branch}
        onChange={(e) => f.setBranch(e.target.value)}
        disabled={f.busy}
      />
      <Button size="lg" variant="outline" className="w-full" onClick={f.doImport} disabled={f.busy}>
        {f.busy ? "拉取中…" : "从 Git 导入"}
      </Button>
      {f.msg && <p className="break-all text-xs text-muted-foreground">{f.msg}</p>}
    </div>
  )
}

function ProjectDetailMobile({
  project,
  onChanged,
}: {
  project: Project
  onChanged: () => void
}) {
  const d = useProjectDetail(project, onChanged)
  const [terminalOpen, setTerminalOpen] = useState(false)

  return (
    <>
      {terminalOpen && (
        <TerminalView projectId={project.id} onExit={() => setTerminalOpen(false)} />
      )}
      {/* 概要卡:操作改整行大按钮,信息改纵向键值行 */}
      <section className="space-y-3 rounded-lg border border-border bg-card p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="min-w-0 flex-1 break-all text-base font-semibold">{project.name}</h2>
        </div>
        <div className="flex gap-2">
          <Button
            size="lg"
            variant="outline"
            className="flex-1"
            title="在项目工作区里开一个终端(闲置 10 分钟自动回收)"
            onClick={() => setTerminalOpen(true)}
          >
            <TerminalSquare className="size-4" strokeWidth={1.75} />
            终端
          </Button>
          {!project.current && (
            <Button
              size="lg"
              variant="outline"
              className="flex-1"
              onClick={() => void d.setAsCurrent()}
            >
              设为当前
            </Button>
          )}
          <Button
            size="lg"
            variant="outline"
            className={cn("text-destructive hover:border-destructive/50", !project.current && "flex-1")}
            onClick={() => void d.del()}
          >
            <Trash2 className="size-4" strokeWidth={1.75} />
            删除
          </Button>
        </div>
        {d.delMsg && <p className="break-all text-xs text-muted-foreground">{d.delMsg}</p>}
        <dl className="space-y-2 border-t border-border/70 pt-2.5 text-[12px]">
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">工作区</dt>
            <dd className="min-w-0 flex-1 break-all font-mono text-[11px]">{project.cwd}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">执行器</dt>
            <dd className="min-w-0 flex-1 break-all font-mono text-[11px]">{project.executor}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">可观测</dt>
            <dd className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
              {d.obs == null ? (
                <span className="text-muted-foreground/70">检测中…</span>
              ) : !d.obs.available ? (
                <span className="text-muted-foreground/70" title="Langfuse 未部署、已停止或管理账号未配置;资源紧张时可保持停用">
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
                      className="min-w-0 flex-1 truncate font-mono text-[11px] text-primary hover:underline"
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
                      className="shrink-0 rounded-md border border-destructive/40 px-2 py-0.5 text-[11px] text-destructive transition-colors hover:bg-destructive/10 disabled:opacity-50"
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
            <dt className="w-16 shrink-0 text-muted-foreground">联系人</dt>
            <dd className="min-w-0 flex-1 break-all font-mono text-[11px]">{project.sender}</dd>
          </div>
          {/* 计划目录:整行点按进编辑(hover 铅笔改点按) */}
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">计划目录</dt>
            <dd className="min-w-0 flex-1">
              {d.planEditing ? (
                <div className="space-y-2">
                  <Input
                    className="h-10 text-[12px]"
                    placeholder={d.planFallback}
                    value={d.planDraft}
                    onChange={(e) => d.setPlanDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void d.savePlan()
                      if (e.key === "Escape") d.cancelPlanEdit()
                    }}
                  />
                  <div className="flex gap-2">
                    <Button size="lg" className="flex-1" onClick={() => void d.savePlan()}>
                      保存
                    </Button>
                    <Button
                      size="lg"
                      variant="outline"
                      className="flex-1"
                      onClick={d.cancelPlanEdit}
                    >
                      取消
                    </Button>
                  </div>
                </div>
              ) : (
                <button
                  className="-mx-2 flex min-h-10 w-[calc(100%+1rem)] items-center gap-2 rounded-md px-2 text-left transition-colors active:bg-muted"
                  onClick={d.startPlanEdit}
                >
                  <span
                    className={cn(
                      "min-w-0 flex-1 break-all font-mono text-[11px]",
                      !d.planDir && "text-muted-foreground/70"
                    )}
                  >
                    {d.planDir || `默认 ${d.planFallback}`}
                  </span>
                  <Pencil className="size-3.5 shrink-0 opacity-50" strokeWidth={1.75} />
                </button>
              )}
              {d.planMsg && <p className="mt-1 break-all text-[10px] text-destructive">{d.planMsg}</p>}
            </dd>
          </div>
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">状态</dt>
            <dd>{project.has_session ? "会话进行中" : "无会话"}</dd>
          </div>
          {/* Token:无 hover,明细直接铺小字 */}
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">Token</dt>
            <dd className="min-w-0 flex-1">
              <span className="tabular-nums">
                {d.usage ? `${fmtTokens(d.usage.total)}(${d.usage.requests} 次)` : "—"}
              </span>
              {d.usage && (
                <p className="mt-0.5 text-[10px] leading-relaxed text-muted-foreground">
                  输入 {fmtTokens(d.usage.input_tokens)} · 输出 {fmtTokens(d.usage.output_tokens)} · 缓存读{" "}
                  {fmtTokens(d.usage.cache_read)}
                </p>
              )}
            </dd>
          </div>
        </dl>
      </section>

      {/* 技能包:卡片纵排,移除按钮放大到触控档 */}
      <section>
        <h3 className="mb-2 text-[13px] font-medium text-muted-foreground">
          技能包 <span className="ml-1 text-[11px] font-normal">点「移除」摘下挂载</span>
        </h3>
        {d.packs.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            尚未开通技能包,到「技能包」页浏览目录
          </p>
        ) : (
          <div className="space-y-2">
            {d.packs.map((p) => (
              <div
                key={p.name}
                className="flex items-center gap-3 rounded-lg border border-border bg-card px-3 py-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm">{p.title}</div>
                  <div className="mt-0.5 break-all text-[11px] leading-relaxed text-muted-foreground">
                    {p.keywords.join(" / ")}
                  </div>
                </div>
                <button
                  onClick={() => d.toggle(p)}
                  className="flex h-10 shrink-0 items-center rounded-md border border-border px-3 text-xs text-muted-foreground transition-colors active:border-destructive/40 active:text-destructive"
                >
                  <X className="mr-0.5 inline size-3.5" />
                  移除
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* 站点:发布/暂停/恢复/删除,API 未上线时卡片内错误态兜底 */}
      <SitesCard projectId={project.id} />

      {/* 项目流水:与桌面同源数据,字号密度收紧 */}
      <section>
        <h3 className="mb-2 text-[13px] font-medium text-muted-foreground">项目流水</h3>
        {d.records.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            该项目还没有消息
          </p>
        ) : (
          <div className="divide-y divide-border rounded-lg border border-border bg-card">
            {d.records.slice(0, 12).map((m) => (
              <div key={m.record_id} className="px-3 py-2.5">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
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
                <p className="mt-1 line-clamp-2 whitespace-pre-wrap break-words text-[13px] leading-relaxed text-foreground/85">
                  {m.text}
                </p>
              </div>
            ))}
          </div>
        )}
      </section>
    </>
  )
}
