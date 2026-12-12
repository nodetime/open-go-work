/** 终端独立页面(/terminal/machine/<id>、/terminal/project/<id>):在新标签页里铺满整屏,
 *  不带应用外壳(侧栏/底栏)——开终端不该把正在看的页面顶掉。 */
import { useCallback, useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import { TerminalView } from "@/components/TerminalView"
import { fetchMachine } from "@/lib/machinesApi"
import { terminalOrigin, terminalTitle, type TerminalTarget } from "@/lib/terminalTarget"


export default function TerminalPage({ target }: { target: TerminalTarget }) {
  const navigate = useNavigate()
  const [machineName, setMachineName] = useState("")
  const fallback = terminalTitle(target)

  // 标签页标题:机器名异步到了就换上,方便多个终端标签页区分
  useEffect(() => {
    document.title = fallback
    if (target.kind !== "machine") return
    let alive = true
    fetchMachine(target.id)
      .then((m) => {
        if (!alive) return
        setMachineName(m.name)
        document.title = terminalTitle(target, m.name)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [target, fallback])

  // 关闭:这个标签页是链接打开的,能直接关;关不掉就退回来源页
  const leave = useCallback(() => {
    window.close()
    window.setTimeout(() => navigate(terminalOrigin(target), { replace: true }), 120)
  }, [navigate, target])

  return (
    <TerminalView target={target} machineName={machineName} onExit={leave} />
  )
}

/** 懒加载这个页面时的占位:与终端同底色,避免先闪一下白。 */
export function TerminalPageFallback() {
  return (
    <div className="flex min-h-dvh items-center justify-center bg-[#1E2721] text-xs text-[#D8E2DC]/70">
      终端加载中…
    </div>
  )
}
