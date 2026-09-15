import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { NeedKeyError } from "@/lib/api"
import {
  fetchPackCatalog,
  fetchProjectPacks,
  grantPackToProject,
  revokePackFromProject,
  type SkillPack,
} from "@/lib/packsApi"

/** 技能包:项目维度开通(选中项目后显示)。 */
export function PackCard({
  projectId,
  projectName,
}: {
  projectId: number | null
  projectName: string
}) {
  const [catalog, setCatalog] = useState<SkillPack[]>([])
  const [owned, setOwned] = useState<SkillPack[]>([])
  const [msg, setMsg] = useState("")
  const [needKey, setNeedKey] = useState(false)

  const load = useCallback(() => {
    fetchPackCatalog()
      .then(setCatalog)
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
    if (projectId != null) {
      fetchProjectPacks(projectId)
        .then(setOwned)
        .catch(() => {})
    } else {
      setOwned([])
    }
  }, [projectId])

  useEffect(() => {
    load()
  }, [load])

  if (needKey) return null

  async function grant(pack: string, alwaysOn: boolean) {
    if (projectId == null) return
    try {
      await grantPackToProject(projectId, pack, alwaysOn)
      setMsg(`已开通 ${pack}${alwaysOn ? "(常驻)" : ""}`)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? `失败:${e.message}` : "失败")
    }
  }

  async function revoke(pack: string) {
    if (projectId == null) return
    try {
      await revokePackFromProject(projectId, pack)
      setMsg(`已收回 ${pack}`)
      load()
    } catch {
      setMsg("收回失败")
    }
  }

  const ownedNames = new Set(owned.map((p) => p.name))

  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium">
            技能包{projectId != null ? ` · 项目「${projectName}」` : " · 先在上方选项目"}
          </span>
        </div>
        <div className="divide-y rounded-md border">
          {catalog.length === 0 && (
            <p className="p-3 text-xs text-muted-foreground">包目录为空。</p>
          )}
          {catalog.map((p) => (
            <div key={p.name} className="flex items-center gap-3 px-3 py-2 text-sm">
              <code className="font-mono font-bold">{p.name}</code>
              <span className="text-xs text-muted-foreground truncate">
                #{p.alias || p.name} · {p.keywords.join("/") || "无关键词"}
              </span>
              <span className="ml-auto flex gap-1">
                {ownedNames.has(p.name) ? (
                  <>
                    <span className="self-center text-[10px] text-primary">
                      {owned.find((o) => o.name === p.name)?.always_on ? "常驻" : "已开通"}
                    </span>
                    <Button
                      size="sm" variant="ghost" className="h-6 px-2 text-xs"
                      onClick={() => revoke(p.name)}
                    >
                      收回
                    </Button>
                  </>
                ) : (
                  <>
                    <Button
                      size="sm" variant="ghost" className="h-6 px-2 text-xs"
                      onClick={() => grant(p.name, false)}
                    >
                      开通
                    </Button>
                    <Button
                      size="sm" variant="ghost" className="h-6 px-2 text-xs"
                      onClick={() => grant(p.name, true)}
                    >
                      常驻
                    </Button>
                  </>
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
