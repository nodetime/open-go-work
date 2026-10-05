import { useCallback, useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import {
  ccInstall,
  ccVersionStatus,
  ccVersions,
  type CCVersionStatus,
} from "@/lib/api"
import { cn } from "@/lib/utils"
import { ArrowUpToLine, History, RefreshCw } from "lucide-react"

/** 设置页:运行时 CC 引擎版本管理(检测/升级/回退,纯工程无 AI)。 */
export function CCVersionCard() {
  const [st, setSt] = useState<CCVersionStatus | null>(null)
  const [vers, setVers] = useState<string[]>([])
  const [pick, setPick] = useState("")
  const [msg, setMsg] = useState("")
  const timer = useRef<number | null>(null)

  const load = useCallback(() => {
    ccVersionStatus()
      .then((s) => {
        setSt(s)
        setMsg("")
        if (!s.busy && timer.current) {
          window.clearInterval(timer.current)
          timer.current = null
        }
      })
      .catch((e: Error) => setMsg(e.message))
  }, [])

  useEffect(() => {
    load()
    return () => {
      if (timer.current) window.clearInterval(timer.current)
    }
  }, [load])

  const act = (version?: string) => {
    setMsg("已发起,安装中…")
    ccInstall(version)
      .then((r) => {
        setMsg(r.msg)
        load()
        // 装包是网络动作(分钟级):轮询直到 busy 结束
        if (!timer.current) timer.current = window.setInterval(load, 3000)
      })
      .catch((e: Error) => setMsg(e.message))
  }

  const openVersions = () => {
    if (vers.length === 0) {
      ccVersions()
        .then(setVers)
        .catch((e: Error) => setMsg(e.message))
    }
  }

  const cur = st?.current ?? "—"
  const latest = st?.latest ?? "—"
  const behind = st?.current && st?.latest && st.current !== st.latest
  const last = st?.last

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="text-sm font-medium">运行时引擎(claude)</div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            当前 <span className="font-mono">{cur}</span>
            {behind ? (
              <>
                {" "}· 最新 <span className="font-mono">{latest}</span>
                <span className="text-amber-600 dark:text-amber-400">(可升级)</span>
              </>
            ) : (
              " · 已是最新"
            )}
          </p>
          <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground/80">
            升级/回退不重启服务,下一个任务即用新版;安装失败自动回退到操作前版本
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button variant="ghost" size="sm" onClick={load} title="重新检测">
            <RefreshCw className="size-3.5" />
          </Button>
          {behind && (
            <Button
              size="sm"
              onClick={() => act()}
              disabled={st?.busy}
              title={`升级到 ${latest}`}
            >
              <ArrowUpToLine className="size-3.5" />
              升级
            </Button>
          )}
        </div>
      </div>

      <div className="mt-3 flex items-center gap-2 border-t border-dashed border-border pt-3">
        <History className="size-3.5 shrink-0 text-muted-foreground" />
        <select
          value={pick}
          onPointerDown={openVersions}
          onFocus={openVersions}
          onChange={(e) => setPick(e.target.value)}
          className="min-w-0 flex-1 rounded-md bg-background px-2.5 py-1.5 font-mono text-xs outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
        >
          <option value="">选择版本(回退/指定安装)…</option>
          {vers.map((v) => (
            <option key={v} value={v}>
              {v}
              {v === st?.current ? " · 当前" : ""}
              {v === st?.latest ? " · 最新" : ""}
            </option>
          ))}
        </select>
        <Button
          variant="outline"
          size="sm"
          disabled={!pick || st?.busy || pick === st?.current}
          onClick={() => {
            act(pick)
            setPick("")
          }}
        >
          安装
        </Button>
      </div>

      {st?.busy && (
        <p className="mt-2 animate-pulse text-xs text-muted-foreground">
          ⏳ 版本操作进行中(npm 下载可达分钟级),完成自动刷新…
        </p>
      )}
      {msg && !st?.busy && <p className="mt-2 text-xs text-muted-foreground">{msg}</p>}
      {last && (
        <p
          className={cn(
            "mt-2 text-[11px] leading-relaxed",
            last.result === "ok" && !last.error
              ? "text-emerald-600 dark:text-emerald-400"
              : "text-destructive",
          )}
        >
          上次操作 {last.at}:{last.from || "?"} → {last.to}
          {last.error ? ` 失败(${last.error})` : " 成功"}
          {last.rollback && last.rollback.result === "failed" && " ⚠️回退也失败,需人工检查"}
        </p>
      )}
    </section>
  )
}
