/** 站点/端口登记页共享逻辑(desktop/mobile 同源,只分皮):
 *  全局端口登记加载、手动释放、轮询刷新;两版 UI 只做渲染。 */
import { useCallback, useEffect, useState } from "react"
import { fetchPortRegistry, releasePort } from "@/features/site/api"
import type { PortRegistryItem } from "@/features/site/meta"

/** 登记页主逻辑。rows===null 表示首拉中(未上线时停在错误态)。 */
export function useRegistry() {
  const [rows, setRows] = useState<PortRegistryItem[] | null>(null)
  const [err, setErr] = useState("")
  const [msg, setMsg] = useState("")
  const [busyPort, setBusyPort] = useState<number | null>(null)

  const reload = useCallback(() => {
    fetchPortRegistry()
      .then((r) => {
        setRows(r)
        setErr("")
      })
      .catch((e: Error) => setErr(e.message))
  }, [])

  useEffect(() => {
    reload()
    // 探活 60s 一轮,页面 10s 轻轮询;隐藏整跳 + 回前台补拍(2026-12-11 网络瘦身)
    const timer = setInterval(() => {
      if (!document.hidden) reload()
    }, 10_000)
    const onVis = () => { if (!document.hidden) reload() }
    document.addEventListener("visibilitychange", onVis)
    return () => {
      clearInterval(timer)
      document.removeEventListener("visibilitychange", onVis)
    }
  }, [reload])

  /** 删除全局站点(级联):停进程+删项目声明+撤登记行;确认后调 DELETE /api/port-registry/{port}。 */
  const release = (port: number) => {
    if (!window.confirm(`删除端口 ${port} 的站点?进程停止、项目级站点与登记一并删除`))
      return
    setMsg("")
    setBusyPort(port)
    releasePort(port)
      .then(() => {
        setMsg(`端口 ${port} 的站点已删除(项目级同步清)`)
        reload()
      })
      .catch((e: Error) => setMsg(e.message))
      .finally(() => setBusyPort(null))
  }

  return { rows, err, msg, busyPort, reload, release }
}

/** 项目名:优先 project_name,没改名退「项目{id}」占位。 */
export function projName(r: PortRegistryItem): string {
  return r.project_name ?? `项目${r.project_id}`
}

/** 项目列显示:「名称 #id」双标识——默认名/重名项目可分,已删项目也能对上号。 */
export function projLabel(r: PortRegistryItem): string {
  return `${projName(r)} #${r.project_id}`
}

/** 探活显示:probe_ok 三态 → 文案。 */
export function probeText(ok: boolean | null): string {
  return ok == null ? "—" : ok ? "✓" : "✗"
}
