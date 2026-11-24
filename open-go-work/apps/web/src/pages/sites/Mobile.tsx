/** 站点/端口登记页·移动版:纵向堆叠——每条登记一张卡(端口大字 +
 *  站点/项目/状态灯),释放钮独立整行(触控目标≥40px);逻辑在 shared。 */
import { siteStatusMeta } from "@/features/site/meta"
import { cn } from "@/lib/utils"
import { probeText, projLabel, useRegistry } from "./shared"

export function SitesMobile() {
  const ctl = useRegistry()

  return (
    <div className="mx-auto w-full max-w-3xl space-y-3 p-3 pb-10">
      <header>
        <h1 className="text-lg font-semibold">站点与端口登记</h1>
        <p className="text-xs text-muted-foreground">
          全平台站点占用(4700-4799);探活 60s 一轮,3 连败置「已挂」
        </p>
      </header>

      {ctl.err && (
        <p className="break-all rounded-lg bg-destructive/10 px-3 py-2.5 text-xs text-destructive">
          端口登记拉取失败({ctl.err})· 端点未上线属预期,可稍后重试
        </p>
      )}
      {ctl.msg && (
        <p className="break-all rounded-lg bg-muted px-3 py-2.5 text-xs text-muted-foreground">
          {ctl.msg}
        </p>
      )}

      {ctl.rows == null ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-10 text-center text-[13px] text-muted-foreground">
          {ctl.err ? "等端点上线后自动恢复" : "加载中…"}
        </p>
      ) : ctl.rows.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-10 text-center text-[13px] text-muted-foreground">
          还没有站点占用端口;到项目详情「站点」卡或 IM 发 /站点 发布
        </p>
      ) : (
        <div className="space-y-2">
          {ctl.rows.map((r) => {
            const meta = siteStatusMeta(r.status)
            return (
              <div key={r.port} className="rounded-lg border bg-card p-3">
                <div className="flex items-center gap-2.5">
                  <span className={cn("size-2 shrink-0 rounded-full", meta.dot)} />
                  <span className="font-mono text-base font-semibold tabular-nums">
                    {r.port}
                  </span>
                  <span className="truncate text-sm">{r.site_name}</span>
                  <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
                    {meta.label}
                  </span>
                </div>
                <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
                  <span>{projLabel(r)}</span>
                  <span className="font-mono">{r.bind_ip}</span>
                  <span className="tabular-nums">
                    探活 {probeText(r.probe_ok)}
                  </span>
                  {r.registered_at && (
                    <span className="tabular-nums">
                      {new Date(r.registered_at).toLocaleString("zh-CN", { hour12: false })}
                    </span>
                  )}
                </div>
                <button
                  disabled={ctl.busyPort === r.port}
                  onClick={() => ctl.release(r.port)}
                  className="mt-2.5 flex h-10 w-full items-center justify-center rounded-md border border-border text-xs text-muted-foreground active:bg-muted disabled:opacity-50"
                >
                  {ctl.busyPort === r.port ? "释放中…" : "释放端口"}
                </button>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
