/** 全局命令面板(Ctrl/Cmd+K,2026-12-11):cmdk 驱动,一处直达——
 *  视图切换 / 会话跳转(项目分组)/ 指令与技能(选中预填输入框)。
 *
 *  - 数据面:打开时才拉(会话=每项目一遍,指令=当前项目),不常驻不轮询
 *  - 动作面:视图 navigate、会话 navigate 深链(/projects/<pid>/s/<cc>)、
 *    指令走 ogw:prefill 事件(useChat 监听预填 + 聚焦,并已切到聊天)
 *  - cmdk 白拿:↑↓/Home/End/PgUp/PgDn + typeahead 键盘导航、listbox/option
 *    无障碍结构、评分过滤(shouldFilter 开)
 */
import { useEffect, useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import { Command } from "cmdk"
import { NAV, VIEW_PATHS } from "@/lib/navViews"
import { fetchSessions } from "@/lib/sessionsApi"
import { fetchCommands, type CommandItem } from "@/lib/commandsApi"
import type { ChatSession } from "@/lib/sessionsApi"

const PLAN: CommandItem = { name: "plan", pack: "", description: "先出方案,批准后执行(审批流)" }

interface SessionHit {
  pid: number
  projectName: string
  s: ChatSession
}

export function CommandPalette({
  open,
  onOpenChange,
  projects,
  currentPid,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  /** App 的项目清单(5s→60s 对账的那份,不另拉) */
  projects: { id: number; name: string }[]
  /** 当前项目:指令按它拉(指令挂在项目挂载包上) */
  currentPid: number | null
}) {
  const navigate = useNavigate()
  const [sessions, setSessions] = useState<SessionHit[]>([])
  const [commands, setCommands] = useState<CommandItem[]>([])

  // 打开时拉一拍(面板是低频入口,不值得为它保活数据)
  useEffect(() => {
    if (!open) return
    let alive = true
    Promise.all(
      projects.map(async (p) => {
        try {
          const list = await fetchSessions(p.id)
          return list.map((s) => ({ pid: p.id, projectName: p.name, s }))
        } catch {
          return []
        }
      }),
    ).then((rows) => alive && setSessions(rows.flat()))
    if (currentPid != null) {
      fetchCommands(currentPid)
        .then((c) => alive && setCommands(c))
        .catch(() => alive && setCommands([]))
    }
    return () => {
      alive = false
    }
  }, [open, projects, currentPid])

  const close = () => onOpenChange(false)

  const goView = (key: keyof typeof VIEW_PATHS) => {
    navigate(VIEW_PATHS[key])
    close()
  }
  const goSession = (hit: SessionHit) => {
    const cc = hit.s.cc_session_id
    navigate(cc ? `/projects/${hit.pid}/s/${cc}` : `/projects`)
    close()
  }
  const prefillCommand = (c: CommandItem) => {
    const text = c.kind === "skill" ? `#${c.pack ? c.pack + ":" : ""}${c.name} ` : `/${c.name} `
    // 聊天在 projects 视图里:先保证站在那,再广播预填(useChat 监听)
    navigate("/projects")
    window.dispatchEvent(new CustomEvent("ogw:prefill", { detail: { text } }))
    close()
  }

  const allCommands = useMemo(() => [PLAN, ...commands], [commands])

  return (
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label="命令面板"
      loop
      contentClassName="anim-fade-up fixed left-1/2 top-[18%] z-50 w-[min(92vw,34rem)] -translate-x-1/2 overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
      overlayClassName="anim-fade"
      shouldFilter
    >
      <Command.Input
        autoFocus
        placeholder="搜索:会话 / 视图 / 指令…"
        className="w-full border-b border-border bg-transparent px-4 py-3 text-sm outline-none placeholder:text-muted-foreground/60"
      />
      <Command.List className="max-h-[50vh] overflow-y-auto p-1.5 text-[13px]">
        <Command.Empty className="px-3 py-6 text-center text-xs text-muted-foreground">
          无匹配
        </Command.Empty>

        <Command.Group heading="视图">
          {NAV.map((n) => (
            <Command.Item
              key={n.key}
              value={`视图 ${n.label} view ${n.key}`}
              onSelect={() => goView(n.key)}
              className="flex min-h-10 cursor-pointer items-center gap-2.5 rounded-lg px-3 data-[selected=true]:bg-muted"
            >
              <span className="text-muted-foreground">▸</span>
              {n.label}
            </Command.Item>
          ))}
        </Command.Group>

        <Command.Group heading="会话">
          {sessions.map((hit) => (
            <Command.Item
              key={`${hit.pid}:${hit.s.id}`}
              value={`会话 ${hit.projectName} ${hit.s.title} ${hit.s.model_alias ?? ""}`}
              onSelect={() => goSession(hit)}
              className="flex min-h-10 cursor-pointer items-center gap-2.5 rounded-lg px-3 data-[selected=true]:bg-muted"
            >
              <span className="min-w-0 flex-1 truncate">
                <span className="text-muted-foreground">{hit.projectName} / </span>
                {hit.s.title || "未命名会话"}
              </span>
              {hit.s.is_current && (
                <span className="shrink-0 rounded-full border border-primary/30 px-1.5 py-px text-[10px] text-primary">当前</span>
              )}
            </Command.Item>
          ))}
        </Command.Group>

        <Command.Group heading="指令与技能(预填到输入框)">
          {allCommands.map((c) => (
            <Command.Item
              key={`${c.pack}:${c.name}`}
              value={`指令 ${c.name} ${c.pack} ${c.description}`}
              onSelect={() => prefillCommand(c)}
              className="flex min-h-10 cursor-pointer items-baseline gap-2 rounded-lg px-3 data-[selected=true]:bg-muted"
            >
              <span className="shrink-0 font-mono text-primary">
                {c.kind === "skill" ? "#" : "/"}
                {c.pack ? c.pack + ":" : ""}
                {c.name}
              </span>
              <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">{c.description}</span>
            </Command.Item>
          ))}
        </Command.Group>
      </Command.List>
      <p className="border-t border-border px-4 py-1.5 text-[10px] text-muted-foreground/70">
        ↑↓ 选择 · Enter 直达 · Esc 关闭
      </p>
    </Command.Dialog>
  )
}
