/** 终端页(「更多」弹层直达):选项目 → 全屏终端。
 *
 *  终端会话在视图切换间保活(App 保活渲染),关页不杀会话——
 *  闲置 10 分钟且无前台进程才由服务端回收(ADR-015 D3)。
 */
import { useState } from "react"
import { TerminalSquare } from "lucide-react"
import { TerminalView } from "@/components/TerminalView"
import type { Project } from "@/lib/projectsApi"

export function TerminalPage({ projects }: { projects: Project[] }) {
  const [pid, setPid] = useState<number | null>(null)
  const cur = projects.find((p) => p.id === pid) ?? null

  if (cur) {
    return <TerminalView projectId={cur.id} onExit={() => setPid(null)} />
  }
  return (
    <div className="mx-auto w-full max-w-3xl space-y-3 p-3 pb-10 sm:p-4">
      <header>
        <h1 className="text-lg font-semibold">终端</h1>
        <p className="text-xs text-muted-foreground">
          选一个项目,直接进它的工作区敲命令;闲置 10 分钟自动回收,关页不丢会话
        </p>
      </header>
      {projects.length === 0 ? (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          还没有项目。先去「项目」页建一个。
        </div>
      ) : (
        <ul className="space-y-2">
          {projects.map((p) => (
            <li key={p.id}>
              <button
                onClick={() => setPid(p.id)}
                className="flex w-full items-center gap-3 rounded-lg border bg-card px-3.5 py-3 text-left transition-colors hover:border-primary/40 active:bg-muted/40"
              >
                <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-muted">
                  <TerminalSquare className="size-4 text-muted-foreground" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{p.name}</span>
                  <span className="block truncate font-mono text-[11px] text-muted-foreground">
                    {p.cwd}
                  </span>
                </span>
                {p.current && (
                  <span className="shrink-0 rounded-sm bg-primary/10 px-2 py-0.5 text-[10px] text-primary">
                    当前
                  </span>
                )}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
