import { useCallback, useEffect, useState } from "react"
import { BindCard } from "@/components/BindCard"
import { Button } from "@/components/ui/button"
import { KeyGate } from "@/components/KeyGate"
import { MessageList } from "@/components/MessageList"
import { PackCard } from "@/components/PackCard"
import { ProjectListCard } from "@/components/ProjectListCard"
import { StatusCard } from "@/components/StatusCard"
import {
  fetchMessages,
  fetchStatus,
  getKey,
  logout,
  NeedKeyError,
  type MessageRecord,
  type StatusResponse,
} from "@/lib/api"
import { fetchProjects, type Project } from "@/lib/projectsApi"

/** 管理台:项目(控制平面)为入口,状态卡 + 技能包 + 双向流水。 */
export function AdminPage() {
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [needKey, setNeedKey] = useState(false)
  const [direction, setDirection] = useState("")
  const [selectedProject, setSelectedProject] = useState<{
    id: number
    name: string
  } | null>(null)
  const [projects, setProjects] = useState<Project[]>([])

  const load = useCallback(() => {
    Promise.all([
      fetchStatus(),
      fetchMessages(direction || undefined),
    ])
      .then(([s, m]) => {
        setStatus(s)
        setRecords(m)
        setNeedKey(false)
      })
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [direction])

  useEffect(() => {
    load()
    const timer = setInterval(load, 5000)
    return () => clearInterval(timer)
  }, [load])

  // 项目列表跟随刷新(选中项重取名等场景)
  useEffect(() => {
    fetchProjects()
      .then((ps) => {
        setProjects(ps)
        if (selectedProject) {
          const hit = ps.find((p) => p.id === selectedProject.id)
          if (hit && hit.name !== selectedProject.name) {
            setSelectedProject({ id: hit.id, name: hit.name })
          }
        }
      })
      .catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [records])

  if (needKey && !getKey()) {
    return (
      <div className="min-h-dvh p-4">
        <KeyGate onSaved={load} />
      </div>
    )
  }

  async function rebind() {
    if (!confirm("解绑当前微信号并清空会话?解绑后需重新扫码登录。")) return
    try {
      const r = await logout()
      alert(r.msg + (r.ok ? "\n然后访问 /login 扫码" : ""))
      load()
    } catch {
      setNeedKey(true)
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-4 pb-16">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">wx-rot-cc 管理台</h1>
        <div className="flex items-center gap-3">
          <span className="text-xs text-muted-foreground">每 5s 自动刷新</span>
          <Button variant="outline" size="sm" onClick={rebind}>
            换绑微信
          </Button>
        </div>
      </header>
      <StatusCard status={status} />
      {status && status.state !== "running" && (
        <BindCard state={status.state} onChange={load} />
      )}
      <ProjectListCard
        selected={selectedProject?.id ?? null}
        onSelect={(id) => {
          const hit = projects.find((p) => p.id === id)
          setSelectedProject(hit ? { id, name: hit.name } : null)
        }}
      />
      <PackCard projectId={selectedProject?.id ?? null} projectName={selectedProject?.name ?? ""} />
      <MessageList
        records={records}
        direction={direction}
        onDirectionChange={setDirection}
        onRenamed={load}
      />
    </div>
  )
}
