import { useCallback, useEffect, useState } from "react"
import { fetchPackCatalog, grantPackToProject, revokePackFromProject, type SkillPack } from "@/lib/packsApi"
import { fetchProjectPacks } from "@/lib/packsApi"
import type { Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import { Sparkles } from "lucide-react"

/** 技能包:目录 + 按项目开通。选中项目后卡片出现挂载开关。 */
export function PacksPage({
  projects,
  onChanged,
}: {
  projects: Project[]
  onChanged: () => void
}) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [catalog, setCatalog] = useState<SkillPack[]>([])
  const [owned, setOwned] = useState<string[]>([])

  useEffect(() => {
    fetchPackCatalog().then(setCatalog).catch(() => {})
  }, [])

  const loadOwned = useCallback(() => {
    if (projectId == null) {
      setOwned([])
      return
    }
    fetchProjectPacks(projectId)
      .then((ps) => setOwned(ps.map((p) => p.name)))
      .catch(() => {})
  }, [projectId])

  useEffect(loadOwned, [loadOwned])

  async function toggle(pack: SkillPack) {
    if (projectId == null) return
    try {
      if (owned.includes(pack.name))
        await revokePackFromProject(projectId, pack.name)
      else await grantPackToProject(projectId, pack.name, false)
      loadOwned()
      onChanged()
    } catch {
      /* 401 由全局轮询兜底 */
    }
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">技能包</h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            可插拔的能力套件,按项目开通,微信里用 #包名 唤醒
          </p>
        </div>
        {projects.length > 0 && (
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            管理项目
            <select
              className="h-8 rounded-md border border-input bg-card px-2 text-xs"
              value={projectId ?? ""}
              onChange={(e) => setProjectId(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">选择项目…</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>

      {catalog.length === 0 ? (
        <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
          目录为空;把包放进服务端 packs/ 目录即在「技能包」出现
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          {catalog.map((p) => {
            const on = owned.includes(p.name)
            return (
              <div
                key={p.name}
                className={cn(
                  "rounded-md border bg-card p-4 transition-colors",
                  on ? "border-primary/50" : "border-border"
                )}
              >
                <div className="flex items-center gap-2">
                  <Sparkles className="size-4 text-primary" strokeWidth={1.75} />
                  <span className="font-medium">{p.title}</span>
                  <span className="font-mono text-[10px] text-muted-foreground">{p.name}</span>
                </div>
                {p.keywords.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {p.keywords.map((k) => (
                      <span
                        key={k}
                        className="rounded-sm bg-muted px-1.5 py-px text-[11px] text-muted-foreground"
                      >
                        {k}
                      </span>
                    ))}
                  </div>
                )}
                <div className="mt-3 flex items-center justify-between">
                  <span className="text-[11px] text-muted-foreground">
                    {p.always_on ? "常驻挂载" : "按需唤醒"}
                  </span>
                  {projectId != null && (
                    <button
                      onClick={() => toggle(p)}
                      className={cn(
                        "rounded-sm border px-2.5 py-1 text-[11px] transition-colors",
                        on
                          ? "border-primary/40 bg-primary/10 text-primary"
                          : "border-border text-muted-foreground hover:border-primary/40 hover:text-primary"
                      )}
                    >
                      {on ? "已开通 ✓" : "开通"}
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
