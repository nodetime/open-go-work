import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { NeedKeyError } from "@/lib/api"
import { fetchPacks, grantPack, type SkillPack } from "@/lib/packsApi"

/** 技能包:目录列表 + 给联系人开通(#点名或常驻)。 */
export function PackCard() {
  const [packs, setPacks] = useState<SkillPack[]>([])
  const [sender, setSender] = useState("")
  const [msg, setMsg] = useState("")
  const [needKey, setNeedKey] = useState(false)

  const load = useCallback(() => {
    fetchPacks()
      .then(setPacks)
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(load, 15000)
    return () => clearInterval(timer)
  }, [load])

  if (needKey) return null

  async function grant(pack: string, alwaysOn: boolean) {
    if (!sender.trim()) {
      setMsg("先在上面填联系人 sender id")
      return
    }
    try {
      await grantPack(sender.trim(), pack, alwaysOn)
      setMsg(`已开通 ${pack}${alwaysOn ? "(常驻)" : ""} → ${sender.trim()}`)
    } catch (e) {
      setMsg(e instanceof Error ? `开通失败:${e.message}` : "开通失败")
    }
  }

  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium">技能包</span>
          <span className="text-xs text-muted-foreground">
            用户发「#唤醒词 任务」即挂载对应包
          </span>
        </div>
        <Input
          placeholder="联系人 sender id(开通目标,从消息流水复制)"
          value={sender}
          onChange={(e) => setSender(e.target.value)}
          className="text-xs"
        />
        <div className="divide-y rounded-md border">
          {packs.length === 0 && (
            <p className="p-3 text-xs text-muted-foreground">
              还没有包。POST /api/packs?name=copywriting&title=文案包&alias=文案
              &keywords=小红书,标题,朋友圈 创建首个包。
            </p>
          )}
          {packs.map((p) => (
            <div key={p.name} className="flex items-center gap-3 px-3 py-2 text-sm">
              <code className="font-mono font-bold">{p.name}</code>
              <span className="text-xs text-muted-foreground truncate">
                #{p.alias || p.name} · {p.keywords.join("/") || "无关键词"}
              </span>
              <span className="ml-auto flex gap-1">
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
              </span>
            </div>
          ))}
        </div>
        {msg && <p className="truncate text-xs text-muted-foreground">{msg}</p>}
      </CardContent>
    </Card>
  )
}
