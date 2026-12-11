/** 侧栏左侧的一级入口图标轨(参照 Qoder):名字收进悬浮提示,宽度全让给内容栏。
 *  「项目」图标上挂进行中数量:有会话在运行时琥珀色脉动,等你审批时数字加环。 */
import { NAV, type View } from "@/lib/navViews"
import { cn } from "@/lib/utils"

export interface RailActivity {
  running: number
  waiting: number
}

export function railBadgeText(a: RailActivity): string {
  const parts = []
  if (a.running > 0) parts.push(`${a.running} 个会话运行中`)
  if (a.waiting > 0) parts.push(`${a.waiting} 个等你审批`)
  return parts.join(",")
}

function RailButton({
  label,
  tip,
  active,
  onClick,
  children,
}: {
  label: string
  tip: string
  active: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      aria-current={active ? "page" : undefined}
      className={cn(
        "group/rail relative grid size-9 place-items-center rounded-lg transition-colors",
        active
          ? "bg-sidebar-active text-grow"
          : "text-sidebar-muted hover:bg-sidebar-active/60 hover:text-sidebar-foreground",
      )}
    >
      {children}
      <span
        role="tooltip"
        className="pointer-events-none absolute left-11 top-1/2 z-40 hidden -translate-y-1/2 whitespace-nowrap rounded-md bg-black/85 px-2 py-1 text-xs text-sidebar-foreground shadow-lg group-hover/rail:block group-focus-visible/rail:block"
      >
        {tip}
      </span>
    </button>
  )
}

export function SideRail({
  view,
  onSwitch,
  activity,
}: {
  view: View
  onSwitch: (v: View) => void
  activity: RailActivity
}) {
  const main = NAV.filter((n) => n.key !== "settings")
  const settings = NAV.find((n) => n.key === "settings")
  const active = activity.running + activity.waiting
  return (
    <nav aria-label="一级入口" className="flex w-[52px] flex-none flex-col items-center gap-1 border-r border-white/5 bg-black/20 py-3">
      {main.map((n) => {
        const Icon = n.icon
        const isProjects = n.key === "projects"
        const tip = isProjects && active > 0 ? `${n.label} · ${railBadgeText(activity)}` : n.label
        return (
          <RailButton key={n.key} label={n.label} tip={tip} active={view === n.key} onClick={() => onSwitch(n.key)}>
            <Icon className="size-[18px]" strokeWidth={1.75} />
            {isProjects && active > 0 && (
              <span
                aria-hidden
                className={cn(
                  "absolute -right-0.5 -top-0.5 grid min-w-4 place-items-center rounded-full bg-accent px-1 text-[9px] font-bold leading-4 text-accent-foreground",
                  activity.waiting > 0 && "ring-2 ring-accent/40",
                  activity.running > 0 && "motion-safe:animate-pulse",
                )}
              >
                {active}
              </span>
            )}
          </RailButton>
        )
      })}
      <span className="flex-1" />
      {settings && (
        <RailButton label={settings.label} tip={settings.label} active={view === settings.key} onClick={() => onSwitch(settings.key)}>
          <settings.icon className="size-[18px]" strokeWidth={1.75} />
        </RailButton>
      )}
    </nav>
  )
}
