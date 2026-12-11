/** 设置页移动版(<768px),按叶子渲染一个分区:
 *  首页 = 目录(每行两行:标题 …… 状态 › / 整行说明,行高≥56px 触控目标);
 *  模型分区 = 现有模型页(只多一行返回入口);
 *  其余四分区 = 「‹ 设置 + 标题 + 说明 + 现有卡片」(纵向堆叠、按钮全宽≥40px)。
 *  保活与路由接线在 ./index,契约与首页状态在 ./shared;桌面皮在 ./Desktop,逻辑不分家。 */
import { Link } from "react-router-dom"
import { ChevronLeft, ChevronRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import { BindCard } from "@/components/BindCard"
import { CCVersionCard } from "@/components/CCVersionCard"
import { OssCard } from "@/components/OssCard"
import { CredsCard } from "@/components/CredsCard"
import { McpCard } from "@/features/mcp/McpCard.mobile"
import { PwCard } from "@/components/PwCard"
import { SkillBackupCard } from "@/components/SkillBackupCard"
import { SystemOpsCard } from "@/components/SystemOpsCard"
import { ModelsMobile } from "@/pages/models/Mobile"
import { TenantsPage } from "@/pages/TenantsPage"
import { SETTINGS_SECTIONS, type SettingsSection } from "@/lib/navViews"
import { cn } from "@/lib/utils"
import { HubDotBadge } from "./HubDotBadge"
import {
  HUB_BLURB,
  buildTime,
  hubDotFor,
  rebind,
  signOut,
  useBuildInfo,
  useHubStatus,
  useProjectTemplates,
  wechatCaption,
  type SettingsSkinProps,
} from "./shared"

/** 分发:首页 / 模型 / 其余四分区。本函数不挂 hook,提前返回是安全的。 */
export function SettingsMobile(props: SettingsSkinProps) {
  const { leaf } = props
  if (leaf === "hub") return <HubMobile {...props} />
  if (leaf === "models") {
    return (
      <ModelsMobile
        onChanged={props.onChanged}
        breadcrumb={<BackLink />}
        tab={props.tab}
        onTabChange={props.onTabChange}
      />
    )
  }
  return <SectionMobile {...props} leaf={leaf} />
}

/** 首页目录:页头 + 五行链接 + 页脚(页脚只在首页出现)。 */
function HubMobile({ visible, status }: SettingsSkinProps) {
  const { model, account } = useHubStatus(visible, status)
  return (
    <>
      <header className="border-b border-border pb-3.5">
        <h1 className="text-lg font-semibold tracking-tight">管理与设置</h1>
        <p className="mt-0.5 text-xs text-muted-foreground">{HUB_BLURB}</p>
      </header>
      <nav aria-label="设置分区" className="mt-6">
        <div className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
          {SETTINGS_SECTIONS.map((s) => {
            const dot = hubDotFor(s.key, model, account)
            return (
              <Link
                key={s.key}
                to={s.path}
                // flex-wrap:说明独占第二行(basis-full);min-h-14 = 56px 触控目标
                className="flex min-h-14 flex-wrap items-center gap-x-3 px-4 py-3 transition-colors hover:bg-muted/50 active:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
              >
                <span className="text-sm font-medium">{s.title}</span>
                <span className="ml-auto flex items-center gap-1.5">
                  <HubDotBadge dot={dot} />
                  <ChevronRight className="size-4 shrink-0 text-muted-foreground/50" strokeWidth={1.75} />
                </span>
                <span className="mt-0.5 basis-full text-xs text-muted-foreground">{s.blurb}</span>
              </Link>
            )
          })}
        </div>
      </nav>
      <p className="mt-6 text-center text-[11px] leading-relaxed text-muted-foreground/60">
        open-go-work · 开放的工作 · 云端智能体 · iLink 官方通道
        <br />build {buildTime}
      </p>
    </>
  )
}

/** 二级页外壳(模型分区除外,它用自己的页头):返回入口 + 标题 + 说明,再一列现有卡片。 */
function SectionMobile({ leaf, status, onChanged, visible }: SettingsSkinProps & { leaf: SettingsSection }) {
  const meta = SETTINGS_SECTIONS.find((s) => s.key === leaf)!
  const running = status?.state === "running"
  return (
    <div>
      <BackLink />
      <header className="border-b border-border pb-3.5">
        <h1 className="text-lg font-semibold tracking-tight">{meta.title}</h1>
        <p className="mt-0.5 text-xs text-muted-foreground">{meta.blurb}</p>
      </header>
      <div className="mt-5 space-y-5">
        {leaf === "account" && (
          <>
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
              <Button variant="outline" className="mt-3 min-h-[40px] w-full" onClick={() => void signOut()}>
                退出登录
              </Button>
            </section>

            <CredsCard />
          </>
        )}

        {leaf === "runtime" && (
          <>
            <SystemOpsCard />

            <CCVersionCard />
            <PwCard />
            <BuildCard />
          </>
        )}

        {leaf === "templates" && <TemplatesCardMobile visible={visible} />}

        {leaf === "tenants" && <TenantsPage embedded />}

        {leaf === "mcp" && <McpCard />}

        {leaf === "storage" && (
          <>
            <OssCard />
            <SkillBackupCard />
          </>
        )}
      </div>
    </div>
  )
}

/** 手机返回入口「‹ 设置」:点按区域 44px 高(min-h-11),视觉上仍是 12px 灰小字。
 *  负 margin 把多出的高度让给上下留白,不把标题往下顶。 */
function BackLink() {
  return (
    <Link
      to="/settings"
      aria-label="返回设置"
      className="-mt-2 -mb-1 inline-flex min-h-11 items-center gap-0.5 px-2 text-xs text-muted-foreground transition-colors hover:text-foreground active:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <ChevronLeft className="size-[18px]" strokeWidth={1.75} />
      设置
    </Link>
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
          tone === "ok" && "text-grow-ink",
          tone === "warn" && "text-accent-foreground",
        )}
      >
        {value ?? "…"}
      </span>
    </div>
  )
}

/** 项目模板(移动版):正文编辑 + 保存;多模板时顶上一排胶囊切换。 */
function TemplatesCardMobile({ visible }: { visible: boolean }) {
  const t = useProjectTemplates(visible)
  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="text-sm font-medium">项目模板</div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        新建项目按模板播种;{"{name}"} 是项目名占位符,保存即生效。
      </p>
      {t.list.length > 1 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {t.list.map((x) => (
            <button
              key={x.id}
              onClick={() => t.pick(x.id)}
              className={
                "rounded-full px-3 py-1 font-mono text-[11px] transition-colors " +
                (x.id === t.current
                  ? "bg-primary/10 text-primary"
                  : "bg-muted text-muted-foreground")
              }
            >
              {x.id}
            </button>
          ))}
        </div>
      )}
      <textarea
        className="mt-2 h-[50vh] w-full resize-y rounded-md border border-input bg-background p-3 font-mono text-[12px] leading-relaxed outline-none focus:border-primary/50"
        spellCheck={false}
        value={t.body}
        onChange={(e) => t.setBody(e.target.value)}
      />
      <button
        onClick={() => void t.save()}
        disabled={t.busy || !t.current}
        className="mt-2 h-10 w-full rounded-md bg-primary text-[14px] font-medium text-primary-foreground disabled:opacity-50"
      >
        保存模板
      </button>
      {t.msg && <p className="mt-1.5 text-xs text-muted-foreground">{t.msg}</p>}
    </section>
  )
}
