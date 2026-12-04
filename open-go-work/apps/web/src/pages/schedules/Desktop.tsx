import { cn } from "@/lib/utils"
import { ChevronDown, Clock3, FileCode2, Pencil, Play, Plus, Trash2, Zap } from "lucide-react"
import { useSchedules } from "./shared"

/** 自动任务页·桌面版:现有布局收编——单列任务卡 + 行内启停/立即执行/编辑/删除,
 *  图标钮常态半透明、hover 复亮;逻辑全在 shared。 */
export function SchedulesDesktop() {
  const ctl = useSchedules()

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 px-4 pb-10">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">自动</h1>
          <p className="text-xs text-muted-foreground">
            到点把指令交给云端智能体执行;失败自动推微信告警
          </p>
        </div>
        <button
          onClick={() => ctl.onAddOpen(!ctl.adding)}
          className="flex items-center gap-1.5 rounded-full bg-primary px-3.5 py-2 text-xs font-medium text-primary-foreground transition-colors hover:bg-primary/90"
        >
          <Plus className="size-3.5" /> 新建
        </button>
      </header>

      {ctl.err && (
        <p className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">{ctl.err}</p>
      )}

      {ctl.adding && (
        <div className="space-y-2.5 rounded-lg border bg-card p-3.5">
          {ctl.editing && (
            <p className="text-xs text-muted-foreground">
              正在编辑「{ctl.editing.name}」,保存后调度即时按新内容生效
            </p>
          )}
          <div className="grid grid-cols-2 gap-1 rounded-full bg-muted p-1 text-xs font-medium">
            {(
              [
                ["prompt", "指令任务(云端智能体执行)"],
                ["script", "脚本任务(零 CC 开销)"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                onClick={() => ctl.setKind(k)}
                className={cn(
                  "rounded-full px-2 py-1.5 transition-colors",
                  ctl.form.kind === k
                    ? "bg-background shadow-sm"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <input
            value={ctl.form.name}
            onChange={(e) => ctl.setField("name", e.target.value)}
            placeholder="任务名(如:每日早报)"
            className="w-full rounded-md bg-background px-3 py-2 text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
          />
          <input
            value={ctl.form.cron}
            onChange={(e) => ctl.setField("cron", e.target.value)}
            placeholder="cron 五段:分 时 日 月 周(如 30 8 * * *)"
            className="w-full rounded-md bg-background px-3 py-2 font-mono text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
          />
          {ctl.form.kind === "script" ? (
            <select
              value={ctl.form.prompt}
              onChange={(e) => ctl.setField("prompt", e.target.value)}
              className="w-full rounded-md bg-background px-3 py-2 font-mono text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
            >
              <option value="">选择脚本…</option>
              {ctl.scripts.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                  {s.doc ? ` · ${s.doc}` : ""}
                </option>
              ))}
            </select>
          ) : (
            <>
              <textarea
                value={ctl.form.prompt}
                onChange={(e) => ctl.setField("prompt", e.target.value)}
                placeholder="到点交给云端智能体的指令(如:执行 morning-brief 出早报并推送)"
                rows={3}
                className="w-full resize-none rounded-md bg-background px-3 py-2 text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
              />
              <input
                value={ctl.form.packs}
                onChange={(e) => ctl.setField("packs", e.target.value)}
                placeholder="随行技能包,逗号分隔(可空,如 zhipu-mcp)"
                className="w-full rounded-md bg-background px-3 py-2 text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
              />
            </>
          )}
          <button
            onClick={ctl.onSubmit}
            disabled={!ctl.form.name.trim() || !ctl.form.prompt.trim()}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            {ctl.editing ? "保存修改" : "创建并装载"}
          </button>
        </div>
      )}

      {ctl.jobs.length === 0 && !ctl.adding && (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          还没有自动任务。点右上「新建」,把周期性的活交给云端智能体。
        </div>
      )}

      {ctl.jobs.map((job) => (
        <div key={job.id} className="overflow-hidden rounded-lg border bg-card">
          <div className="flex items-center gap-3 p-3.5">
            <span
              className={cn(
                "mt-0.5 size-2 shrink-0 rounded-full",
                job.enabled ? "bg-grow" : "bg-muted-foreground/30",
              )}
            />
            <button onClick={() => ctl.onOpen(job)} className="min-w-0 flex-1 text-left">
              <div className="flex items-baseline gap-2">
                <span className="truncate text-sm font-medium">{job.name}</span>
                {job.kind === "script" ? (
                  <span className="flex shrink-0 items-center gap-0.5 rounded bg-muted px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                    <FileCode2 className="size-2.5" /> 脚本
                  </span>
                ) : null}
                <span className="shrink-0 text-xs text-muted-foreground">{job.cron_hint}</span>
              </div>
              <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] text-muted-foreground">
                <span className="font-mono">{job.cron}</span>
                <span className="flex items-center gap-0.5">
                  <Clock3 className="size-3" />
                  {job.enabled ? `下次 ${job.next_run_at ?? "—"}` : "已停用"}
                </span>
                {job.last_run_at && <span>上次 {job.last_run_at}</span>}
                {job.kind === "prompt" && job.packs.length > 0 && (
                  <span>包:{job.packs.join("、")}</span>
                )}
              </div>
            </button>
            <button
              onClick={() => ctl.onToggle(job)}
              title={job.enabled ? "停用" : "启用"}
              className={cn(
                "relative h-5 w-9 shrink-0 rounded-full transition-colors",
                job.enabled ? "bg-grow" : "bg-muted",
              )}
            >
              <span
                className={cn(
                  "absolute top-0.5 size-4 rounded-full bg-white transition-all",
                  job.enabled ? "left-4.5" : "left-0.5",
                )}
              />
            </button>
            <button
              onClick={() => ctl.onRunNow(job)}
              title="立即执行一次"
              className="rounded-md p-1.5 text-muted-foreground opacity-60 transition-opacity hover:bg-muted hover:opacity-100"
            >
              <Zap className="size-4" />
            </button>
            <button
              onClick={() => ctl.onOpen(job)}
              title="详情与执行历史"
              className="rounded-md p-1.5 text-muted-foreground opacity-60 transition-opacity hover:bg-muted hover:opacity-100"
            >
              <ChevronDown
                className={cn("size-4 transition-transform", ctl.openId === job.id && "rotate-180")}
              />
            </button>
            <button
              onClick={() => ctl.onDelete(job)}
              title="删除"
              className="rounded-md p-1.5 text-muted-foreground opacity-60 transition-opacity hover:bg-destructive/10 hover:text-destructive hover:opacity-100"
            >
              <Trash2 className="size-4" />
            </button>
          </div>

          {ctl.openId === job.id && (
            <div className="space-y-3 border-t bg-muted/30 px-3.5 py-3">
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <p className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                    {job.kind === "script" ? "绑定脚本(服务端受控目录直跑,零模型开销)" : "任务指令"}
                  </p>
                  <button
                    onClick={() => ctl.onEditOpen(job)}
                    title="编辑任务(指令/cron/包)"
                    className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-muted-foreground opacity-70 transition-opacity hover:bg-muted hover:opacity-100"
                  >
                    <Pencil className="size-3" /> 编辑
                  </button>
                </div>
                <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap break-all rounded-md bg-background/60 p-2.5 font-mono text-xs leading-relaxed text-foreground/85">
                  {job.kind === "script" ? job.prompt : job.prompt}
                </pre>
              </div>
              <div>
                <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                  执行历史
                </p>
                {ctl.runs.length === 0 ? (
                  <p className="text-xs text-muted-foreground">还没有执行记录</p>
                ) : (
                  <ul className="space-y-1.5">
                    {ctl.runs.map((r) => (
                      <li key={r.id} className="flex items-start gap-2 text-xs">
                        <span
                          className={cn(
                            "mt-1 size-1.5 shrink-0 rounded-full",
                            r.status === "ok"
                              ? "bg-grow"
                              : r.status === "failed"
                                ? "bg-destructive"
                                : "bg-accent",
                          )}
                        />
                        <div className="min-w-0">
                          <span className="text-muted-foreground">{r.started_at}</span>{" "}
                          <span className="text-foreground/80">
                            {r.status === "failed" ? r.error : r.output.slice(0, 80) || "完成"}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </div>
      ))}

      <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        <Play className="size-3" />
        任务由服务进程内的调度器驱动,服务重启后自动恢复装载
      </p>
    </div>
  )
}
