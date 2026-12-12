/** IM 页:渠道(微信/飞书/钉钉)与会话/群的归口。
 *  上半是各渠道的接入与策略卡片,下半是「会话与群」清单(当前指向哪个项目、最近活跃)。
 *  后续「把某个群固定到某个项目」(IM - 项目 - 群)在清单行上演进,数据面见 /api/im/endpoints。 */
import { useCallback, useEffect, useRef, useState } from "react"
import { DingtalkCard } from "@/components/DingtalkCard"
import { FeishuCard } from "@/components/FeishuCard"
import { WechatCard } from "@/components/WechatCard"
import { onHubChange } from "@/hooks/useHubSocket"
import type { StatusResponse } from "@/lib/api"
import { fetchDingtalk } from "@/lib/dingtalkApi"
import { fetchFeishu } from "@/lib/feishuApi"
import { fetchImEndpoints } from "@/lib/imApi"
import { channelSummaries, type ImChannelConnection, type ImEndpoint } from "@/lib/imModel"
import { ChannelTiles } from "./im/ChannelTiles"
import { EndpointList } from "./im/EndpointList"

const REFRESH_MS = 15000

export function ImPage({
  status,
  onChanged,
  active,
}: {
  status: StatusResponse | null
  onChanged: () => void
  active: boolean
}) {
  const [endpoints, setEndpoints] = useState<ImEndpoint[] | null>(null)
  const [error, setError] = useState("")
  const [feishu, setFeishu] = useState<ImChannelConnection | null>(null)
  const [dingtalk, setDingtalk] = useState<ImChannelConnection | null>(null)
  const [openKey, setOpenKey] = useState<string | null>(null)
  const aliveRef = useRef(true)

  const reload = useCallback(async () => {
    // 摘要条的两个通道状态:失败就保持旧值,不影响清单加载
    void fetchFeishu().then((v) => aliveRef.current && setFeishu(v)).catch(() => {})
    void fetchDingtalk().then((v) => aliveRef.current && setDingtalk(v)).catch(() => {})
    try {
      const next = await fetchImEndpoints()
      if (!aliveRef.current) return
      setEndpoints(next)
      setError("")
    } catch (e) {
      if (aliveRef.current) setError(e instanceof Error ? e.message : "未知错误")
    }
  }, [])

  // 页面保活常驻:只有可见时才拉,切走不白耗请求
  useEffect(() => {
    aliveRef.current = true
    if (!active) {
      return () => {
        aliveRef.current = false
      }
    }
    void reload()
    const timer = window.setInterval(() => void reload(), REFRESH_MS)
    const off = onHubChange(() => void reload())
    return () => {
      aliveRef.current = false
      window.clearInterval(timer)
      off()
    }
  }, [active, reload])

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-5 sm:px-6">
      <header className="border-b border-border pb-4">
        <h1 className="text-xl font-semibold tracking-tight">IM</h1>
        <p className="mt-0.5 text-[13px] text-muted-foreground">
          微信、飞书、钉钉的接入与策略,以及所有会话和群当前对接的项目。
        </p>
      </header>

      <section className="mt-5" aria-labelledby="im-channels">
        <h2 id="im-channels" className="mb-3 text-sm font-semibold">
          通道
        </h2>
        <ChannelTiles
          summaries={channelSummaries({ wechatRunning: status?.state === "running", feishu, dingtalk })}
          openKey={openKey}
          onToggle={(key) => setOpenKey((cur) => (cur === key ? null : key))}
          panels={{
            ilink: <WechatCard status={status} onChanged={onChanged} />,
            feishu: <FeishuCard />,
            dingtalk: <DingtalkCard />,
          }}
        />
      </section>

      <section className="mt-7" aria-labelledby="im-endpoints">
        <h2 id="im-endpoints" className="mb-3 text-sm font-semibold">
          会话与群
        </h2>
        <EndpointList endpoints={endpoints} error={error} />
      </section>
    </div>
  )
}
