declare const __BUILD_TIME__: string

import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { BindCard } from "@/components/BindCard"
import { CCVersionCard } from "@/components/CCVersionCard"
import { OssCard } from "@/components/OssCard"
import { CredsCard } from "@/components/CredsCard"
import { McpCard as McpCardDesktop } from "@/components/desktop/McpCard"
import { McpCard as McpCardMobile } from "@/components/mobile/McpCard"
import { useIsMobile } from "@/hooks/useIsMobile"
import { PwCard } from "@/components/PwCard"
import { SkillBackupCard } from "@/components/SkillBackupCard"
import { fetchBuildInfo, logout, type BuildInfo, type StatusResponse } from "@/lib/api"

/** 设置:账号会话 + 微信绑定。 */
export function SettingsPage({
  status,
  onChanged,
}: {
  status: StatusResponse | null
  onChanged: () => void
}) {
  const running = status?.state === "running"
  const isMobile = useIsMobile()

  async function rebind() {
    if (!confirm("解绑当前微信号并清空全部会话?解绑后需重新扫码登录。")) return
    try {
      const r = await logout()
      alert(r.msg + (r.ok ? "\n然后在下方扫码重新绑定。" : ""))
      onChanged()
    } catch {
      alert("解绑请求失败,请重试")
    }
  }

  async function signOut() {
    localStorage.removeItem("admin_key")
    location.reload()
  }

  return (
    <div className="max-w-xl space-y-6">
      <header className="border-b border-border pb-4">
        <h1 className="text-xl font-semibold tracking-tight">设置</h1>
        <p className="mt-0.5 text-[13px] text-muted-foreground">控制台账号与微信通道</p>
      </header>

      <CredsCard />

      {isMobile ? <McpCardMobile /> : <McpCardDesktop />}

      <section className="rounded-lg border border-border bg-card p-4">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-sm font-medium">微信通道</div>
            <p className="mt-0.5 text-xs text-muted-foreground">
              {running
                ? "已绑定,机器人在线接单中"
                : "未绑定或已掉线,需要扫码重新登录"}
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={rebind} disabled={!status}>
            解绑重登
          </Button>
        </div>
        {status && !running && (
          <div className="mt-4 border-t border-dashed border-border pt-4">
            <BindCard state={status.state} onChange={onChanged} />
          </div>
        )}
      </section>

      <section className="rounded-lg border border-border bg-card p-4">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-sm font-medium">控制台会话</div>
            <p className="mt-0.5 text-xs text-muted-foreground">
              退出后需重新输入账号密码
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={signOut}>
            退出登录
          </Button>
        </div>
      </section>

      <CCVersionCard />

      <OssCard />

      <SkillBackupCard />

      <PwCard />

      <BuildCard />

      <p className="text-center text-[11px] text-muted-foreground/60">
        wx-rot-cc · 微信个人号的 Claude Code 数字员工 · iLink 官方通道
        <br />build {__BUILD_TIME__}
      </p>
    </div>
  )
}

/** 构建指纹:后端 git commit/分支/时间——SaaS 化交付定位「跑的是哪一版」。 */
function BuildCard() {
  const [info, setInfo] = useState<BuildInfo | null>(null)
  useEffect(() => {
    fetchBuildInfo().then(setInfo).catch(() => setInfo(null))
  }, [])
  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="text-sm font-medium">构建信息</div>
      <div className="mt-1.5 grid grid-cols-[64px_1fr] gap-y-1 text-xs text-muted-foreground">
        <span>commit</span>
        <span className="font-mono text-foreground/80">{info?.commit ?? "…"}</span>
        <span>分支</span>
        <span className="font-mono text-foreground/80">{info?.branch ?? "…"}</span>
        <span>提交于</span>
        <span className="tabular-nums text-foreground/80">{info?.committed_at ?? "…"}</span>
        <span>工作区</span>
        <span className={info?.dirty === "干净" ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600 dark:text-amber-400"}>
          {info?.dirty ?? "…"}
        </span>
      </div>
      <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
        报障时附上 commit 值即可精确定位版本
      </p>
    </section>
  )
}
