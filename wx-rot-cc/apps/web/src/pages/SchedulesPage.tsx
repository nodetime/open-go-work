import { useCallback, useEffect, useState } from "react"
import {
  createJob,
  deleteJob,
  listJobs,
  listRuns,
  listScripts,
  runNow,
  toggleJob,
  type CronJobItem,
  type CronRunItem,
  type ScriptItem,
} from "@/lib/scheduleApi"
import { cn } from "@/lib/utils"
import { ChevronDown, Clock3, FileCode2, Play, Plus, Trash2, Zap } from "lucide-react"

/** 定时任务:两种形态——指令(交给数字员工,花 token)与脚本(受控直跑,零开销)。 */
export function SchedulesPage() {
  const [jobs, setJobs] = useState<CronJobItem[]>([])
  const [err, setErr] = useState("")
  const [openId, setOpenId] = useState<number | null>(null)
  const [runs, setRuns] = useState<CronRunItem[]>([])
  const [adding, setAdding] = useState(false)
  const [scripts, setScripts] = useState<ScriptItem[]>([])
  const [form, setForm] = useState({
    name: "",
    cron: "30 8 * * *",
    prompt: "",
    packs: "",
    kind: "prompt" as "prompt" | "script",
  })

  const reload = useCallback(() => {
    listJobs()
      .then(setJobs)
      .catch((e: Error) => setErr(e.message))
  }, [])

  useEffect(() => {
    reload()
  }, [reload])

  const onToggle = (job: CronJobItem) => {
    toggleJob(job.id, !job.enabled)
      .then(() => reload())
      .catch((e: Error) => setErr(e.message))
  }

  const onDelete = (job: CronJobItem) => {
    if (!window.confirm(`删除任务「${job.name}」及其执行历史?不可恢复。`)) return
    deleteJob(job.id)
      .then(() => reload())
      .catch((e: Error) => setErr(e.message))
  }

  const onOpen = (job: CronJobItem) => {
    if (openId === job.id) {
      setOpenId(null)
      return
    }
    setOpenId(job.id)
    listRuns(job.id)
      .then(setRuns)
      .catch((e: Error) => setErr(e.message))
  }

  const onCreate = () => {
    setErr("")
    createJob({
      name: form.name.trim(),
      cron: form.cron.trim(),
      prompt: form.prompt.trim(),
      packs: form.packs.split(/[,，\s]+/).filter(Boolean),
      kind: form.kind,
    })
      .then(() => {
        setAdding(false)
        setForm({ name: "", cron: "30 8 * * *", prompt: "", packs: "", kind: "prompt" })
        reload()
      })
      .catch((e: Error) => setErr(e.message))
  }

  const onAddOpen = (open: boolean) => {
    setAdding(open)
    if (open && scripts.length === 0) {
      listScripts()
        .then(setScripts)
        .catch(() => setScripts([]))
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 p-4 pb-10">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">定时任务</h1>
          <p className="text-xs text-muted-foreground">
            到点把指令交给数字员工执行;失败自动推微信告警
          </p>
        </div>
        <button
          onClick={() => onAddOpen(!adding)}
          className="flex items-center gap-1.5 rounded-full bg-primary px-3.5 py-2 text-xs font-medium text-primary-foreground active:scale-95"
        >
          <Plus className="size-3.5" /> 新建
        </button>
      </header>

      {err && (
        <p className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">{err}</p>
      )}

      {adding && (
        <div className="space-y-2.5 rounded-lg border bg-card p-3.5">
          <div className="grid grid-cols-2 gap-1 rounded-full bg-muted p-1 text-xs font-medium">
            {(
              [
                ["prompt", "📝 指令 · 数字员工"],
                ["script", "⚙️ 脚本 · 零开销"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                onClick={() => setForm({ ...form, kind: k, prompt: "" })}
                className={cn(
                  "rounded-full px-2 py-1.5 transition-colors",
                  form.kind === k
                    ? "bg-background shadow-sm"
                    : "text-muted-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <input
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            placeholder="任务名(如:每日早报)"
            className="w-full rounded-md bg-background px-3 py-2 text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
          />
          <input
            value={form.cron}
            onChange={(e) => setForm({ ...form, cron: e.target.value })}
            placeholder="cron 五段:分 时 日 月 周(如 30 8 * * *)"
            className="w-full rounded-md bg-background px-3 py-2 font-mono text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
          />
          {form.kind === "script" ? (
            <select
              value={form.prompt}
              onChange={(e) => setForm({ ...form, prompt: e.target.value })}
              className="w-full rounded-md bg-background px-3 py-2 font-mono text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
            >
              <option value="">选择脚本…</option>
              {scripts.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                  {s.doc ? ` · ${s.doc}` : ""}
                </option>
              ))}
            </select>
          ) : (
            <>
              <textarea
                value={form.prompt}
                onChange={(e) => setForm({ ...form, prompt: e.target.value })}
                placeholder="到点交给数字员工的指令(如:执行 morning-brief 出早报并推送)"
                rows={3}
                className="w-full resize-none rounded-md bg-background px-3 py-2 text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
              />
              <input
                value={form.packs}
                onChange={(e) => setForm({ ...form, packs: e.target.value })}
                placeholder="随行技能包,逗号分隔(可空,如 zhipu-mcp)"
                className="w-full rounded-md bg-background px-3 py-2 text-sm outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
              />
            </>
          )}
          <button
            onClick={onCreate}
            disabled={!form.name.trim() || !form.prompt.trim()}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-40 active:scale-95"
          >
            创建并装载
          </button>
        </div>
      )}

      {jobs.length === 0 && !adding && (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          还没有定时任务。点右上「新建」,把周期性的活交给数字员工。
        </div>
      )}

      {jobs.map((job) => (
        <div key={job.id} className="overflow-hidden rounded-lg border bg-card">
          <div className="flex items-center gap-3 p-3.5">
            <span
              className={cn(
                "mt-0.5 size-2 shrink-0 rounded-full",
                job.enabled ? "bg-emerald-500" : "bg-muted-foreground/30",
              )}
            />
            <button
              onClick={() => onOpen(job)}
              className="min-w-0 flex-1 text-left active:opacity-70"
            >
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
              onClick={() => onToggle(job)}
              title={job.enabled ? "停用" : "启用"}
              className={cn(
                "relative h-5 w-9 shrink-0 rounded-full transition-colors",
                job.enabled ? "bg-emerald-500" : "bg-muted",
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
              onClick={() => {
                runNow(job.id)
                  .then(() => setErr(`已触发「${job.name}」,稍后点历史看结果`))
                  .catch((e: Error) => setErr(e.message))
              }}
              title="立即执行一次"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-muted lg:opacity-60 lg:hover:opacity-100"
            >
              <Zap className="size-4" />
            </button>
            <button
              onClick={() => onOpen(job)}
              title="详情与执行历史"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-muted lg:opacity-60 lg:hover:opacity-100"
            >
              <ChevronDown
                className={cn("size-4 transition-transform", openId === job.id && "rotate-180")}
              />
            </button>
            <button
              onClick={() => onDelete(job)}
              title="删除"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive lg:opacity-60 lg:hover:opacity-100"
            >
              <Trash2 className="size-4" />
            </button>
          </div>

          {openId === job.id && (
            <div className="space-y-3 border-t bg-muted/30 px-3.5 py-3">
              <div>
                <p className="mb-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                  {job.kind === "script" ? "绑定脚本(服务端受控目录直跑,零模型开销)" : "任务指令"}
                </p>
                <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap break-all rounded-md bg-background/60 p-2.5 font-mono text-xs leading-relaxed text-foreground/85">
                  {job.kind === "script" ? `⚙️ ${job.prompt}` : job.prompt}
                </pre>
              </div>
              <div>
                <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                  执行历史
                </p>
                {runs.length === 0 ? (
                <p className="text-xs text-muted-foreground">还没有执行记录</p>
              ) : (
                <ul className="space-y-1.5">
                  {runs.map((r) => (
                    <li key={r.id} className="flex items-start gap-2 text-xs">
                      <span
                        className={cn(
                          "mt-1 size-1.5 shrink-0 rounded-full",
                          r.status === "ok"
                            ? "bg-emerald-500"
                            : r.status === "failed"
                              ? "bg-destructive"
                              : "bg-amber-500",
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
