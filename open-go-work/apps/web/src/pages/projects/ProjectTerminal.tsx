/** 项目级「打开终端」:桌面/移动共用。终端 cwd=项目根(远端项目则在其归属节点上)。
 *  机器不可用(离线/评估未过/吊销)时置灰并说明原因,与聊天页的只读锁同源(projectLock)。 */
import { Suspense, useState } from "react"
import { TerminalSquare } from "lucide-react"
import { RootErrorBoundary } from "@/components/RootErrorBoundary"
import { Button } from "@/components/ui/button"
import { lazyRetry } from "@/lib/lazy"
import { projectLock } from "@/lib/machines"
import type { Project } from "@/lib/projectsApi"

const TerminalView = lazyRetry(() =>
  import("@/components/TerminalView").then((mod) => ({ default: mod.TerminalView })))

export function ProjectTerminalButton({
  project,
  size = "sm",
  className,
}: {
  project: Project
  size?: "sm" | "lg"
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const lock = projectLock(project.machine)
  return (
    <>
      <Button
        size={size}
        variant="outline"
        className={className}
        disabled={lock.locked}
        title={lock.locked ? lock.reason : "在项目工作区打开终端"}
        onClick={() => setOpen(true)}
      >
        <TerminalSquare className={size === "lg" ? "size-4" : "size-3.5"} strokeWidth={1.75} />
        打开终端
      </Button>
      {open && (
        <RootErrorBoundary compact>
          <Suspense fallback={null}>
            <TerminalView target={{ kind: "project", id: project.id }} onExit={() => setOpen(false)} />
          </Suspense>
        </RootErrorBoundary>
      )}
    </>
  )
}
