/** 设置页桌面版(≥768px),按叶子渲染一个分区:
 *  首页 = 目录(五行整行链接,带边框圆角容器);模型分区 = 现有模型页(全宽,只多一行面包屑);
 *  其余四分区 = 「面包屑 + 标题 + 说明 + 现有卡片」(max-w-3xl 单列)。
 *  保活与路由接线在 ./index,契约与首页状态在 ./shared;手机皮在 ./Mobile,逻辑不分家。 */
import { Link } from "react-router-dom"
import { ChevronRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import { BindCard } from "@/components/BindCard"
import { CCVersionCard } from "@/components/CCVersionCard"
import { OssCard } from "@/components/OssCard"
import { CredsCard } from "@/components/CredsCard"
import { McpCard } from "@/features/mcp/McpCard.desktop"
import { PwCard } from "@/components/PwCard"
import { SkillBackupCard } from "@/components/SkillBackupCard"
import { SystemOpsCard } from "@/components/SystemOpsCard"
import { ModelsDesktop } from "@/pages/models/Desktop"
import { TenantsPage } from "@/pages/TenantsPage"
import { SETTINGS_SECTIONS, type SettingsSection } from "@/lib/navViews"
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
export function SettingsDesktop(props: SettingsSkinProps) {
  const { leaf } = props
  if (leaf === "hub") return <HubDesktop {...props} />
  if (leaf === "models") {
    return (
      <ModelsDesktop
        onChanged={props.onChanged}
        breadcrumb={<Crumb />}
        tab={props.tab}
        onTabChange={props.onTabChange}
      />
    )
  }
  return <SectionDesktop {...props} leaf={leaf} />
}

/** 首页目录:页头 + 五行链接 + 页脚(页脚只在首页出现)。 */
function HubDesktop({ visible, status }: SettingsSkinProps) {
  const { model, account } = useHubStatus(visible, status)
  return (
    <>
      <header className="max-w-3xl border-b border-border pb-4">
        <h1 className="text-xl font-semibold tracking-tight">管理与设置</h1>
        <p className="mt-0.5 text-[13px] text-muted-foreground">{HUB_BLURB}</p>
      </header>
      <nav aria-label="设置分区" className="mt-6 max-w-3xl">
        <div className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
          {SETTINGS_SECTIONS.map((s) => {
            const Icon = s.icon
            const dot = hubDotFor(s.key, model, account)
            return (
              <Link
                key={s.key}
                to={s.path}
                // ring-inset:容器 overflow-hidden,外扩的焦点环会被裁掉
                className="flex items-center gap-2 px-4 py-2.5 transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
              >
                <span className="flex size-9 shrink-0 items-center justify-center text-muted-foreground">
                  <Icon className="size-[18px]" strokeWidth={1.75} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">{s.title}</span>
                  <span className="mt-0.5 block text-xs text-muted-foreground">{s.blurb}</span>
                </span>
                <HubDotBadge dot={dot} />
                <ChevronRight className="size-4 shrink-0 text-muted-foreground/50" strokeWidth={1.75} />
              </Link>
            )
          })}
        </div>
      </nav>
      <p className="mt-6 text-center text-[11px] text-muted-foreground/60">
        open-go-work · 开放的工作 · 云端智能体 · iLink 官方通道
        <br />build {buildTime}
      </p>
    </>
  )
}

/** 二级页外壳(模型分区除外,它用自己的页头):面包屑 + 标题 + 说明,再一列现有卡片。 */
function SectionDesktop({ leaf, status, onChanged, visible }: SettingsSkinProps & { leaf: SettingsSection }) {
  const meta = SETTINGS_SECTIONS.find((s) => s.key === leaf)!
  const running = status?.state === "running"
  return (
    <div className="max-w-3xl">
      <Crumb />
      <header className="mt-2 border-b border-border pb-4">
        <h1 className="text-xl font-semibold tracking-tight">{meta.title}</h1>
        <p className="mt-0.5 text-[13px] text-muted-foreground">{meta.blurb}</p>
      </header>
      <div className="mt-6 space-y-6">
        {leaf === "account" && (
          <>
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
                <Button variant="outline" size="sm" onClick={() => void signOut()}>
                  退出登录
                </Button>
              </div>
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

        {leaf === "templates" && <TemplatesCard visible={visible} />}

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

/** 桌面面包屑「设置 ›」:12px 灰,悬停变深;真链接,可右键新标签打开。 */
function Crumb() {
  return (
    <Link
      to="/settings"
      className="mb-2 inline-flex items-center gap-1 rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      设置
      <ChevronRight className="size-3.5" strokeWidth={1.75} />
    </Link>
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
        <span className={info?.dirty === "干净" ? "text-grow-ink" : "text-accent-foreground"}>
          {info?.dirty ?? "…"}
        </span>
      </div>
      <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
        报障时附上 commit 值即可精确定位版本
      </p>
    </section>
  )
}

/** 项目模板(桌面版):列表切换 + 正文编辑 + 保存。 */
function TemplatesCard({ visible }: { visible: boolean }) {
  const t = useProjectTemplates(visible)
  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="text-sm font-medium">项目模板</div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        新建项目按模板播种 AGENTS.md 与三流目录;{"{name}"} 是项目名占位符。
        保存即生效——之后的新建与「刷新模板」都用新正文,已有项目在项目详情页点刷新即对齐。
      </p>
      {t.list.length > 1 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {t.list.map((x) => (
            <button
              key={x.id}
              onClick={() => t.pick(x.id)}
              className={
                "rounded-md px-2.5 py-1 font-mono text-[11px] transition-colors " +
                (x.id === t.current
                  ? "bg-primary/10 text-primary"
                  : "bg-muted text-muted-foreground hover:text-foreground")
              }
            >
              {x.id}
            </button>
          ))}
        </div>
      )}
      <textarea
        className="mt-2 h-[46vh] w-full resize-y rounded-md border border-input bg-background p-3 font-mono text-[12px] leading-relaxed outline-none focus:border-primary/50"
        spellCheck={false}
        value={t.body}
        onChange={(e) => t.setBody(e.target.value)}
      />
      <div className="mt-2 flex items-center gap-3">
        <Button size="sm" onClick={() => void t.save()} disabled={t.busy || !t.current}>
          保存模板
        </Button>
        {t.msg && <span className="text-xs text-muted-foreground">{t.msg}</span>}
      </div>
    </section>
  )
}
