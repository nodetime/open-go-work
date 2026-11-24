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
    const timer = setInterval(reload, 10_000) // 探活 60s 一轮,页面 10s 轻轮询
    return () => clearInterval(timer)
  }, [reload])

  /** 手动释放端口(防抢占的兜底阀;确认后调 DELETE /api/port-registry/{port})。 */
  const release = (port: number) => {
    if (!window.confirm(`释放端口 ${port}?占用站点不会被杀,但登记被清,可被其他项目抢占`))
      return
    setMsg("")
    setBusyPort(port)
    releasePort(port)
      .then(() => {
        setMsg(`端口 ${port} 已释放`)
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
