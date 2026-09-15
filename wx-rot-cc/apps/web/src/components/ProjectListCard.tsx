import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { NeedKeyError } from "@/lib/api"
import { createProject, fetchProjects, selectProject, type Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"

/** 项目列表(登录后的主入口):新建 + 设当前 + 选中联动技能包。 */
export function ProjectListCard({
  selected,
  onSelect,
}: {
  selected: number | null
  onSelect: (id: number) => void
}) {
  const [projects, setProjects] = useState<Project[]>([])
  const [sender, setSender] = useState("")
  const [name, setName] = useState("")
  const [msg, setMsg] = useState("")
  const [needKey, setNeedKey] = useState(false)

  const load = useCallback(() => {
    fetchProjects()
      .then(setProjects)
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(load, 10000)
    return () => clearInterval(timer)
  }, [load])

  if (needKey) return null

  async function create() {
    if (!sender.trim() || !name.trim()) {
      setMsg("sender 和项目名都要填")
      return
    }
    try {
      await createProject(sender.trim(), name.trim())
      setMsg(`项目「${name.trim()}」已创建`)
      setName("")
      load()
    } catch (e) {
      setMsg(e instanceof Error ? `创建失败:${e.message}` : "创建失败")
    }
  }

  async function makeCurrent(p: Project) {
    try {
      await selectProject(p.id, p.sender)
      setMsg(`「${p.name}」已设为当前(微信普通消息将进入它)`)
      load()
    } catch {
      setMsg("设置失败")
    }
  }

  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium">项目(控制平面)</span>
          <span className="text-xs text-muted-foreground">
            微信发「#项目名 任务」直达 ·「/切换 名」换当前
          </span>
        </div>
        <div className="flex gap-2">
          <Input
            placeholder="联系人 sender id"
            value={sender}
            onChange={(e) => setSender(e.target.value)}
            className="text-xs w-40"
          />
          <Input
            placeholder="新项目名(如 店铺)"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="text-xs"
          />
          <Button size="sm" onClick={create}>
            新建
          </Button>
        </div>
        <div className="divide-y rounded-md border">
          {projects.length === 0 && (
            <p className="p-3 text-xs text-muted-foreground">
              还没有项目;用户在微信发首条消息会自动建「默认项目」。
            </p>
          )}
          {projects.map((p) => (
            <div
              key={p.id}
              className={cn(
                "flex items-center gap-3 px-3 py-2 text-sm",
                selected === p.id && "bg-primary/5"
              )}
            >
              <button
                className="font-medium hover:underline"
                onClick={() => onSelect(p.id)}
              >
                {p.name}
              </button>
              {p.current && (
                <span className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary">
                  当前
                </span>
              )}
              <span className="text-xs text-muted-foreground truncate">
                {p.sender.slice(0, 12)}… · 包 {p.pack_count} ·{" "}
                {p.has_session ? "会话进行中" : "无会话"}
              </span>
              <span className="ml-auto flex gap-1">
                {!p.current && (
                  <Button
                    size="sm" variant="ghost" className="h-6 px-2 text-xs"
                    onClick={() => makeCurrent(p)}
                  >
                    设为当前
                  </Button>
                )}
              </span>
            </div>
          ))}
        </div>
        {msg && <p className="truncate text-xs text-muted-foreground">{msg}</p>}
      </CardContent>
    </Card>
  )
}
