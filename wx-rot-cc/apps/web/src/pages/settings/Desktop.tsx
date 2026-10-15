/** 设置页桌面版(≥768px):现有布局收编——max-w-xl 单列卡片流,
 *  MCP 板块直接用 desktop 版组件;保留紧凑小按钮与 hover 语义。逻辑同源 ./shared。 */
import { Button } from "@/components/ui/button"
import { BindCard } from "@/components/BindCard"
import { CCVersionCard } from "@/components/CCVersionCard"
import { OssCard } from "@/components/OssCard"
import { CredsCard } from "@/components/CredsCard"
import { McpCard } from "@/components/desktop/McpCard"
import { PwCard } from "@/components/PwCard"
import { SkillBackupCard } from "@/components/SkillBackupCard"
import {
  buildTime,
  rebind,
  signOut,
  useBuildInfo,
  wechatCaption,
  type SettingsProps,
} from "./shared"

/** 设置桌面版:账号会话 + 微信通道 + 各运维板块。 */
export function SettingsDesktop({ status, onChanged }: SettingsProps) {
  const running = status?.state === "running"

  return (
    <div className="max-w-xl space-y-6">
      <header className="border-b border-border pb-4">
        <h1 className="text-xl font-semibold tracking-tight">设置</h1>
        <p className="mt-0.5 text-[13px] text-muted-foreground">控制台账号与微信通道</p>
      </header>

      <CredsCard />

      <McpCard />

      <section className="rounded-lg border border-border bg-card p-4">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-sm font-medium">微信通道</div>
            <p className="mt-0.5 text-xs text-muted-foreground">{wechatCaption(running)}</p>
          </div>
          <Button variant="outline" size="sm" onClick={() => rebind(onChanged)} disabled={!status}>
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
            <p className="mt-0.5 text-xs text-muted-foreground">退出后需重新输入账号密码</p>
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
        <br />build {buildTime}
      </p>
    </div>
  )
}

/** 构建指纹(桌面版):后端 git commit/分支/时间——标签-值两列网格对齐。 */
function BuildCard() {
  const info = useBuildInfo()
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
