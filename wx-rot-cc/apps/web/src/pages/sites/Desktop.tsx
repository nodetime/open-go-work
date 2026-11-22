/** 站点/端口登记页·桌面版(≥768px):全平台端口登记表格——项目/ip/端口/
 *  站点/登记时间/状态/探活 + 手动释放;逻辑在 shared,此处只做渲染。 */
import { siteStatusMeta } from "@/features/site/meta"
import { cn } from "@/lib/utils"
import { RefreshCw } from "lucide-react"
import { probeText, projName, useRegistry } from "./shared"

export function SitesDesktop() {
  const ctl = useRegistry()

  return (
    <div className="space-y-6">
      <header className="flex items-start justify-between border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">站点与端口登记</h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            全平台站点占用一览(端口段 4700-4799);探活 60s 一轮,3 连败置「已挂」
          </p>
        </div>
        <button
          className="rounded-md p-1.5 text-muted-foreground opacity-60 transition-opacity hover:opacity-100"
          title="刷新"
          onClick={ctl.reload}
        >
          <RefreshCw className="size-4" />
        </button>
      </header>

      {ctl.err && (
        <p className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
          端口登记拉取失败({ctl.err})· 端点未上线属预期,可稍后重试
        </p>
      )}
      {ctl.msg && (
        <p className="rounded-lg bg-muted px-3 py-2 text-xs text-muted-foreground">{ctl.msg}</p>
      )}

      {ctl.rows == null ? (
        <p className="rounded-lg border border-dashed border-border px-6 py-10 text-center text-[13px] text-muted-foreground">
          {ctl.err ? "等端点上线后自动恢复" : "加载中…"}
        </p>
      ) : ctl.rows.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-6 py-10 text-center text-[13px] text-muted-foreground">
          还没有站点占用端口;到项目详情「站点」卡或 IM 发 /站点 发布
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border bg-card">
          <table className="w-full min-w-[720px] text-left text-[13px]">
            <thead>
              <tr className="border-b border-border text-[11px] uppercase tracking-wider text-muted-foreground">
                <th className="px-4 py-2.5 font-medium">项目名称</th>
                <th className="px-4 py-2.5 font-medium">IP</th>
                <th className="px-4 py-2.5 font-medium">端口</th>
                <th className="px-4 py-2.5 font-medium">站点</th>
                <th className="px-4 py-2.5 font-medium">登记时间</th>
                <th className="px-4 py-2.5 font-medium">状态</th>
                <th className="px-4 py-2.5 font-medium">探活</th>
                <th className="px-4 py-2.5 text-right font-medium">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {ctl.rows.map((r) => {
                const meta = siteStatusMeta(r.status)
                return (
                  <tr key={r.port} className="hover:bg-muted/40">
                    <td className="px-4 py-2.5">
                      {projName(r)}{" "}
                      <span className="text-[11px] text-muted-foreground">
                        #{r.project_id}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-[11px] text-muted-foreground">
                      {r.bind_ip}
                    </td>
                    <td className="px-4 py-2.5 font-mono tabular-nums">{r.port}</td>
                    <td className="px-4 py-2.5">{r.site_name}</td>
                    <td className="px-4 py-2.5 tabular-nums text-muted-foreground">
                      {r.registered_at
                        ? new Date(r.registered_at).toLocaleString("zh-CN", { hour12: false })
                        : "—"}
                    </td>
                    <td className="px-4 py-2.5">
                      <span className="flex items-center gap-1.5">
                        <span className={cn("size-1.5 rounded-full", meta.dot)} />
                        {meta.label}
                      </span>
                    </td>
                    <td
                      className={cn(
                        "px-4 py-2.5",
                        r.probe_ok === false && "text-destructive"
                      )}
                      title={r.last_probe_at ?? undefined}
                    >
                      {probeText(r.probe_ok)}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        disabled={ctl.busyPort === r.port}
                        onClick={() => ctl.release(r.port)}
                        className="rounded-md border border-border px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:border-destructive/40 hover:text-destructive disabled:opacity-50"
                      >
                        {ctl.busyPort === r.port ? "释放中…" : "释放"}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
