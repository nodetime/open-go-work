declare const __BUILD_TIME__: string

import { Button } from "@/components/ui/button"
import { BindCard } from "@/components/BindCard"
import { CCVersionCard } from "@/components/CCVersionCard"
import { logout, type StatusResponse } from "@/lib/api"

/** 设置:账号会话 + 微信绑定。 */
export function SettingsPage({
  status,
  onChanged,
}: {
  status: StatusResponse | null
  onChanged: () => void
}) {
  const running = status?.state === "running"

  async function rebind() {
    if (!confirm("解绑当前微信号并清空全部会话?解绑后需重新扫码登录。")) return
    const r = await logout()
    alert(r.msg + (r.ok ? "\n然后在下方扫码重新绑定。" : ""))
    onChanged()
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
          <Button variant="outline" size="sm" onClick={rebind} disabled={running === false && !status}>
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

      <p className="text-center text-[11px] text-muted-foreground/60">
        wx-rot-cc · 微信个人号的 Claude Code 数字员工 · iLink 官方通道
        <br />build {__BUILD_TIME__}
      </p>
    </div>
  )
}
