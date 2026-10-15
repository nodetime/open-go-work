/** 设置页移动版(<768px):纵向堆叠、动作按钮全宽且触控目标≥40px、
 *  密度收紧;MCP 板块直接用 mobile 版组件;hover 语义→点按反馈。逻辑同源 ./shared。 */
import { Button } from "@/components/ui/button"
import { BindCard } from "@/components/BindCard"
import { CCVersionCard } from "@/components/CCVersionCard"
import { OssCard } from "@/components/OssCard"
import { CredsCard } from "@/components/CredsCard"
import { McpCard } from "@/components/mobile/McpCard"
import { PwCard } from "@/components/PwCard"
import { SkillBackupCard } from "@/components/SkillBackupCard"
import { cn } from "@/lib/utils"
import {
  buildTime,
  rebind,
  signOut,
  useBuildInfo,
  wechatCaption,
  type SettingsProps,
} from "./shared"

/** 设置移动版:文案与动作纵向堆叠,按钮不再挤在标题右侧。 */
export function SettingsMobile({ status, onChanged }: SettingsProps) {
  const running = status?.state === "running"

  return (
    <div className="space-y-5">
      <header className="border-b border-border pb-3.5">
        <h1 className="text-lg font-semibold tracking-tight">设置</h1>
        <p className="mt-0.5 text-xs text-muted-foreground">控制台账号与微信通道</p>
      </header>

      <CredsCard />

      <McpCard />

      {/* 微信通道:说明在上、按钮全宽在下;掉线时扫码区随其后 */}
      <section className="rounded-lg border border-border bg-card p-3.5">
        <div className="text-sm font-medium">微信通道</div>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
          {wechatCaption(running)}
        </p>
        <Button
          variant="outline"
          className="mt-3 min-h-[40px] w-full"
          onClick={() => rebind(onChanged)}
          disabled={!status}
        >
          解绑重登
        </Button>
        {status && !running && (
          <div className="mt-3.5 border-t border-dashed border-border pt-3.5">
            <BindCard state={status.state} onChange={onChanged} />
          </div>
        )}
      </section>

      <section className="rounded-lg border border-border bg-card p-3.5">
        <div className="text-sm font-medium">控制台会话</div>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
          退出后需重新输入账号密码
        </p>
        <Button variant="outline" className="mt-3 min-h-[40px] w-full" onClick={signOut}>
          退出登录
        </Button>
      </section>

      <CCVersionCard />

      <OssCard />

      <SkillBackupCard />

      <PwCard />

      <BuildCard />

      <p className="text-center text-[11px] leading-relaxed text-muted-foreground/60">
        wx-rot-cc · 微信个人号的 Claude Code 数字员工 · iLink 官方通道
        <br />build {buildTime}
      </p>
    </div>
  )
}

/** 构建指纹(移动版):行式读数——标签居左、值居右,
 *  commit/分支长串 break-all 折行,不去撑宽屏幕。 */
function BuildCard() {
  const info = useBuildInfo()
  return (
    <section className="rounded-lg border border-border bg-card p-3.5">
      <div className="text-sm font-medium">构建信息</div>
      <div className="mt-1.5 space-y-1 text-xs text-muted-foreground">
        <BuildRow label="commit" value={info?.commit} mono />
        <BuildRow label="分支" value={info?.branch} mono />
        <BuildRow label="提交于" value={info?.committed_at} />
        <BuildRow
          label="工作区"
          value={info?.dirty}
          tone={info?.dirty === "干净" ? "ok" : "warn"}
        />
      </div>
      <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
        报障时附上 commit 值即可精确定位版本
      </p>
    </section>
  )
}

/** 构建信息行:标签左、值右;mono 用于 git 标识串。 */
function BuildRow({
  label,
  value,
  mono = false,
  tone,
}: {
  label: string
  value: string | undefined
  mono?: boolean
  tone?: "ok" | "warn"
}) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <span className="shrink-0">{label}</span>
      <span
        className={cn(
          "min-w-0 break-all text-right",
          mono && "font-mono text-foreground/80",
          !mono && !tone && "tabular-nums text-foreground/80",
          tone === "ok" && "text-emerald-600 dark:text-emerald-400",
          tone === "warn" && "text-amber-600 dark:text-amber-400",
        )}
      >
        {value ?? "…"}
      </span>
    </div>
  )
}
