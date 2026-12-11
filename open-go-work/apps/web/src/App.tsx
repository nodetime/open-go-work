import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { motion } from "motion/react"
import { useLocation, useNavigate } from "react-router-dom"
import { KeyGate } from "@/components/KeyGate"
import { Sheet } from "@/components/Sheet"
import { CommandPalette } from "@/components/CommandPalette"
import { ProjectTree } from "@/components/ProjectTree"
import { NewProjectDialog } from "@/components/NewProjectCard"
import { panelHandleCls, usePanelWidth } from "@/hooks/usePanelWidth"
import { onHubChange, useHubSocket } from "@/hooks/useHubSocket"
import { ProjectsPage } from "@/pages/ProjectsPage"
// 低频视图按需加载(2026-12-11 首屏瘦身):首访才拉 chunk,保活/memo 机制
// 不变;recharts(用量图表)随设置页出主 chunk,聊天首屏不再背它
import { Suspense, lazy } from "react"
import type { ComponentType } from "react"
const lazyPage = <P,>(load: () => Promise<{ [K in string]: ComponentType<P> }>, name: string) =>
  lazy(() => load().then((m) => ({ default: m[name] as ComponentType<P> })))
const MessagesPage = lazyPage(() => import("@/pages/MessagesPage"), "MessagesPage")
const PacksPage = lazyPage(() => import("@/pages/PacksPage"), "PacksPage")
const SchedulesPage = lazyPage(() => import("@/pages/SchedulesPage"), "SchedulesPage")
const SettingsPage = lazyPage(() => import("@/pages/SettingsPage"), "SettingsPage")
const SitesPage = lazyPage(() => import("@/pages/SitesPage"), "SitesPage")
const MachinesPage = lazyPage(() => import("@/pages/machines"), "MachinesPage")
import {
  fetchMessages,
  fetchStatus,
  getKey,
  NeedKeyError,
  type MessageRecord,
  type StatusResponse,
} from "@/lib/api"
import {
  NAV,
  TAB_BAR,
  MORE_VIEWS,
  VIEW_PATHS,
  PATH_VIEWS,
  SETTINGS_HUB_ROUTE,
  legacyViewRedirect,
  savedView,
  savedViewPath,
  settingsRouteFromPath,
  viewFromPath,
  type SettingsRoute,
  type View,
} from "@/lib/navViews"
import { useVitals } from "@/hooks/useVitals"
import { vitalLamps } from "@/features/vitals/meta"
import { fetchProjects, type Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import {
  ChevronDown,
  FolderPlus,
  MoreHorizontal,
  X,
} from "lucide-react"

declare const __BUILD_TIME__: string

/** 重页面 memo:props 引用稳定后,App 轮询/切 tab 不再触发其重渲染。 */
const MProjectsPage = memo(ProjectsPage)
const MMessagesPage = memo(MessagesPage)
const MPacksPage = memo(PacksPage)
const MSchedulesPage = memo(SchedulesPage)
const MSitesPage = memo(SitesPage)
const MMachinesPage = memo(MachinesPage)
const MSettingsPage = memo(SettingsPage)

/** 内容相同不换引用:5s 轮询的 setState 不再连环触发全树重渲染。
 * status 的 uptime_sec 归一到分钟再比(侧栏显示本来就是分钟粒度)。 */
function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

function sameStatus(a: StatusResponse | null, b: StatusResponse): boolean {
  if (a == null) return false
  const norm = (s: StatusResponse) => ({ ...s, uptime_sec: Math.floor((s.uptime_sec ?? 0) / 60) })
  return sameJson(norm(a), norm(b))
}

/** 布局壳:深松侧栏 + 纸面内容区。视图是 URL 的派生态(react-router),
 *  保活渲染(visited + hidden)照旧——切 tab 不卸载、不重拉数据。
 *
 * / 与未知路径兜底读 localStorage 的上次视图(老用户与 device_matrix 无感);
 * chat 三层路径 /chat/:pid/s/:sid 透传 ChatPage,选中项变化 replace 回写。
 * 设置二级页面(/settings/<分区>)首段仍是 settings,分区解析结果作为 prop 传给 SettingsPage,
 * 设置内部的保活由该页自管(IA 七 2026-11-30:模型并入设置)。
 * 视图表/兜底映射在 lib/navViews.ts(纯源,tests 直测;IA 六定稿:概览退役)。 */
const VIEW_KEY = "open-go-work.view"

/** 六个 lazy 视图的 chunk 预取(与 lazyPage 的 import 同源,vite 复用同一 chunk) */
function prefetchViews(): void {
  void import("@/pages/MessagesPage")
  void import("@/pages/PacksPage")
  void import("@/pages/SchedulesPage")
  void import("@/pages/SitesPage")
  void import("@/pages/machines")
  void import("@/pages/SettingsPage")
}

/** /projects/:projectId/s/:ccSessionId 解析;会话段用 cc_session_id(UUID,ADR-007
 * 公开标识),不用库内自增行号——行号重建库即漂移且泄露内部计数。 */
/** /d = 项目详情态(IA 二次校正:详情入口在全局左栏,URL 化跨栏同步)。 */
function chatRouteIds(pathname: string): {
  projectId: number | null
  sessionCc: string | null
  detailPid: number | null
} {
  const m = /^\/projects(?:\/(\d+))?(?:\/s\/([A-Za-z0-9-]{8,64})|(\/d))?/.exec(pathname)
  return {
    projectId: m && m[1] ? Number(m[1]) : null,
    sessionCc: (m && m[2]) || null,
    detailPid: m && m[3] && m[1] ? Number(m[1]) : null,
  }
}

/** 旧 /chat/… 深链 → /projects/…(微信推送的历史卡片全是旧链,必须兼容)。 */
function chatLegacyRedirect(pathname: string): string | null {
  if (!pathname.startsWith("/chat")) return null
  return "/projects" + pathname.slice("/chat".length)
}

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()
  // 视图不再是 state:URL 首段派生,刷新/分享/前进后退天然一致;
  // 未知路径(含退役的 /overview)以 localStorage 存量收口;/models 这一帧也先这么落,
  // 随即被下方 effect 的旧链规则接去 /settings/models
  const view = viewFromPath(location.pathname) ?? savedView(localStorage.getItem(VIEW_KEY))
  // 设置分区从路径派生。引用随 pathname 稳定——memo 过的 SettingsPage 不被 5s 轮询打穿;
  // 不认识的子路径当帧先按首页渲染,下方 effect 随即 replace 回 /settings
  const settingsRoute = useMemo<SettingsRoute>(
    () => settingsRouteFromPath(location.pathname) ?? SETTINGS_HUB_ROUTE,
    [location.pathname],
  )
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [needKey, setNeedKey] = useState(false)
  // 访问过即保活:切 tab 只切 hidden,不卸载——不重拉数据、图表动画不重放
  const [visited, setVisited] = useState<Set<View>>(() => new Set([view]))
  // 保活集合的 ref 镜像:轮询读它读「messages 是否访问过」,不进 effect deps
  const visitedRef = useRef(visited)
  // 左栏(导航+会话树)可拖宽:与右文件栏同款,288 上限防挤扁中栏
  const leftPanel = usePanelWidth({
    storageKey: "ogw_navpanel_w", def: 232, min: 200, max: 328, anchor: "left",
  })
  const [moreOpen, setMoreOpen] = useState(false)

  // 低频视图空闲预取(2026-12-11 手机白屏修复):首屏稳定后闲时把五个
  // lazy chunk 拉进 HTTP 缓存——切 tab 时 chunk 已在,零等待。3G 实测
  // 修复前设置页首访 3.8s 白屏(recharts chunk);预取后命中缓存即时挂载。
  useEffect(() => {
    const t = typeof window.requestIdleCallback === "function"
      ? window.requestIdleCallback(() => prefetchViews())
      : window.setTimeout(prefetchViews, 2000)
    return () => {
      window.clearTimeout(t)
      window.cancelIdleCallback?.(t as number)
    }
  }, [])

  // 全局命令面板(Ctrl/Cmd+K,2026-12-11):一处直达视图/会话/指令
  const [paletteOpen, setPaletteOpen] = useState(false)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        setPaletteOpen((v) => !v)
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, []) // 移动端「更多」弹层
  const [newProjOpen, setNewProjOpen] = useState(false) // 新建项目弹卡(一级动作)
  // IA 六定稿:树区折叠态——「项目」tab 行是开关(项目视图内点行收/放)
  const [treeCollapsed, setTreeCollapsed] = useState(false)

  const load = useCallback(() => {
    Promise.all([fetchStatus(), fetchMessages(), fetchProjects()])
      .then(([s, m, p]) => {
        setNeedKey(false)
        setStatus((prev) => (sameStatus(prev, s) ? prev : s))
        setRecords((prev) => (sameJson(prev, m) ? prev : m))
        setProjects((prev) => (sameJson(prev, p) ? prev : p))
      })
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [])

  // 枢纽 WS(2026-12-11 网络 20 倍):status/projects/messages 的主通道变
  // 事件驱动——后端指纹一变就推,这里收到立即拉;轮询退位 60s 对账兜底
  useHubSocket()
  useEffect(() => {
    load()
    const tick = () => {
      if (document.hidden) return
      if (visitedRef.current.has("messages")) {
        load()
      } else {
        Promise.all([fetchStatus(), fetchProjects()])
          .then(([st, pr]) => {
            setNeedKey(false)
            setStatus((prev) => (sameStatus(prev, st) ? prev : st))
            setProjects((prev) => (sameJson(prev, pr) ? prev : pr))
          })
          .catch((e: unknown) => {
            if (e instanceof NeedKeyError) setNeedKey(true)
          })
      }
    }
    const timer = setInterval(tick, 60000)
    const onVis = () => { if (!document.hidden) tick() }
    const offHub = onHubChange(tick)
    document.addEventListener("visibilitychange", onVis)
    return () => {
      clearInterval(timer)
      offHub()
      document.removeEventListener("visibilitychange", onVis)
    }
  }, [load])

  // 路由落位:累加保活集合;/ 与未知路径 replace 到上次视图(写透的 open-go-work.view)
  useEffect(() => {
    // 旧深链 replace 到新家:不 push,免得后退又弹回死链
    const legacy = chatLegacyRedirect(location.pathname) ?? legacyViewRedirect(location.pathname)
    if (legacy) {
      navigate(legacy, { replace: true })
      return
    }
    setVisited((prev) => {
      const next = prev.has(view) ? prev : new Set(prev).add(view)
      visitedRef.current = next
      return next
    })
    const seg = location.pathname.split("/")[1] ?? ""
    if (!(seg in PATH_VIEWS)) {
      navigate(savedViewPath(localStorage.getItem(VIEW_KEY)), { replace: true })
      return
    }
    // /settings/<不认识>:首段合法所以上面的兜底管不到,这里单独收口
    if (seg === "settings" && settingsRouteFromPath(location.pathname) == null) {
      navigate("/settings", { replace: true })
    }
  }, [view, location.pathname, navigate])

  // tab 切换 = push 导航(浏览器前进/后退可用);visited 照旧在落位 effect 累加
  // 切视图淡入(2026-12-11 体验):保活架构 DOM 不重挂,CSS 动画不重播——
  // 用一次性 flashView 标记给「刚切到的视图」挂 anim-fade,播完即清
  const [flashView, setFlashView] = useState<View | null>(null)
  const switchView = useCallback((v: View) => {
    setMoreOpen(false)
    setFlashView(v)
    localStorage.setItem(VIEW_KEY, v) // 写透:/ 兜底与 device_matrix 依赖它
    navigate(VIEW_PATHS[v])
  }, [navigate])

  // chat 选中项回写 URL(replace,不刷历史)。守卫必须闭包最新 pathname:
  // 子组件(ChatPage)的回写 effect 先于本组件任何 effect 执行,切走视图的
  // 那一拍若读到旧路径,会把用户刚 push 的 /projects 拽回 chat
  const syncChatRoute = useCallback(
    (pid: number | null, cc: string | null) => {
      if (!location.pathname.startsWith("/projects")) return
      if (/\/d$/.test(location.pathname)) return // 详情态:选中回写不抹 /d 段
      navigate(
        pid == null ? "/projects" : `/projects/${pid}${cc == null ? "" : `/s/${cc}`}`,
        { replace: true },
      )
    },
    [navigate, location.pathname]
  )
  const chatIds = chatRouteIds(location.pathname)
  // 命脉灯(概览退役,灯位下沉左栏底部)。必须在下方 needKey early return
  // 之前调用:挂在 return 后会在 401→needKey 翻转时跳过该 hook,炸
  // "Rendered fewer hooks"(实测偶发白屏的根因,2026-11-26 修复)
  const vitals = useVitals()

  if (needKey && !getKey()) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-sidebar p-4">
        <div className="w-full max-w-sm rounded-lg border border-white/10 bg-card p-6 shadow-2xl">
          <div className="mb-5 flex items-center gap-2.5">
            <Mark />
            <div>
              <div className="text-sm font-semibold">open-go-work</div>
              <div className="text-xs text-muted-foreground">Cloud Agents · 云端工作台</div>
            </div>
          </div>
          <KeyGate onSaved={load} />
        </div>
      </div>
    )
  }

  const running = status?.state === "running"

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[216px_1fr]">
      {/* 移动端顶栏:品牌 + 通道状态,导航全在底部 tab */}
      <header className="sticky top-0 z-20 flex items-center gap-2 bg-sidebar px-4 py-1.5 text-sidebar-foreground lg:hidden">
        <Mark dark />
        <span className="text-[13px] font-semibold">open-go-work</span>
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-sidebar-muted">
          <span
            className="inline-block size-1.5 rounded-full"
            style={{ background: running ? "var(--primary)" : "var(--destructive)" }}
          />
          {status ? (running ? "在线" : "离线") : "连接中"}
        </span>
      </header>

      {/* 桌面侧栏:唯一的重色块 */}
      <aside
        className="sticky top-0 relative hidden h-dvh flex-col bg-sidebar px-3 py-5 text-sidebar-foreground lg:flex min-h-0"
        style={{ width: leftPanel.width }}
      >
        {/* 右缘拖宽把手:左栏(导航+会话树)可拖,与右文件栏同款交互 */}
        <div
          role="separator"
          aria-orientation="vertical"
          title="拖动调宽(双击复位)"
          {...leftPanel.handleProps}
          className={panelHandleCls("left")}
        />
        <div className="mb-8 flex items-center gap-2.5 px-2">
          <Mark dark />
          <div>
            <div className="text-sm font-semibold tracking-wide">open-go-work</div>
            <div className="text-[11px] text-sidebar-muted">Cloud Agents · 云端工作台</div>
          </div>
        </div>
        {/* IA 六定稿(2026-11-25):概览退役——上组 = 项目/消息;
            「项目」tab 行是树区开关:不在项目视图点行=切过去并展开,
            在项目视图再点一次=收/放整棵树(垂直空间还给左栏)。 */}
        <nav className="space-y-0.5">
          {NAV.filter((n) => ["projects", "messages"].includes(n.key)).map((n) =>
            n.key === "projects" ? (
              <NavBtn
                key={n.key}
                n={n}
                active={view === n.key}
                onClick={() => {
                  if (view !== "projects") {
                    setTreeCollapsed(false)
                    switchView("projects")
                  } else {
                    setTreeCollapsed((v) => !v)
                  }
                }}
                chevron={!treeCollapsed}
              />
            ) : (
              <NavBtn key={n.key} n={n} active={view === n.key} onClick={() => switchView(n.key)} />
            )
          )}
          {/* 一级动作 tab:新建项目(2026-11-23,用户要求显眼入口;非视图,点击开弹卡不高亮;
              IA 六定稿:唯一入口——树底不再放) */}
          <button
            onClick={() => setNewProjOpen(true)}
            className="flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm text-sidebar-muted transition-colors hover:bg-sidebar-active/50 hover:text-sidebar-foreground"
          >
            <FolderPlus className="size-4" strokeWidth={1.75} />
            新建项目
          </button>
        </nav>
        {/* 树区折叠:grid-rows 过渡(与树内项目收合同款技巧),0fr 时 flex 让位 */}
        <div
          className={cn(
            "grid min-h-0 transition-[grid-template-rows] duration-200",
            treeCollapsed ? "grid-rows-[0fr] flex-none" : "grid-rows-[1fr] flex-1"
          )}
        >
          <div className="flex min-h-0 flex-col overflow-hidden">
            <ProjectTree
              projects={projects}
              activePid={chatIds.projectId}
              activeCc={chatIds.sessionCc}
              onChanged={load}
            />
          </div>
        </div>
        <nav className="mt-3 space-y-0.5 border-t border-sidebar-active/60 pt-2">
          {NAV.filter((n) => !["projects", "messages"].includes(n.key)).map((n) => (
            <NavBtn key={n.key} n={n} active={view === n.key} onClick={() => switchView(n.key)} />
          ))}
        </nav>
        {/* 底部状态(IA 六定稿:概览退役,命脉灯下沉至此):在线/运行 + 双灯 */}
        <div className="mt-auto px-3 py-2 text-[11px] leading-relaxed text-sidebar-muted">
          <div>
            <span className="mr-1.5 inline-block size-1.5 rounded-full align-middle"
              style={{ background: running ? "var(--primary)" : "var(--destructive)",
                boxShadow: "0 0 0 1.5px rgba(255,255,255,.4)" }} />
            {status ? (running ? "机器人在线" : "机器人离线") : "连接中"}
            {status?.uptime_sec != null && (
              <span className="ml-1.5 tabular-nums">已运行 {fmtUptime(status.uptime_sec)}</span>
            )}
          </div>
          <div className="mt-0.5">
            {vitalLamps(vitals).map((l) => (
              <span
                key={l.key}
                title={l.ok ? l.note : `${l.note}`}
                className="mr-2.5 inline-flex items-center gap-1"
              >
                <span
                  className="inline-block size-1.5 rounded-full align-middle"
                  style={{ background: l.ok ? "var(--primary)" : "var(--destructive)" }}
                />
                {l.key}
                {!l.ok && <span className="text-destructive">{l.note}</span>}
              </span>
            ))}
          </div>
        </div>
      </aside>

      <main className="min-w-0 w-full px-4 pb-[calc(4.75rem+env(safe-area-inset-bottom))] sm:px-5 lg:pb-0">
        {/* 保活渲染:访问过的视图常驻(仅首访挂载),当前视图 block、其余 hidden;
            Suspense 兜 lazy 首访(空闲预取后通常命中缓存;极端弱网的兜底
            是居中加载态,不再是白屏) */}
        <Suspense
          fallback={
            <div className="flex min-h-40 items-center justify-center gap-1.5 text-xs text-muted-foreground/60">
              <span className="size-1.5 animate-pulse rounded-full bg-primary" />
              加载中…
            </div>
          }
        >
        {NAV.filter((n) => visited.has(n.key)).map((n) => (
          <div
            key={n.key}
            className={cn(view === n.key ? "block" : "hidden", flashView === n.key && "anim-fade")}
            onAnimationEnd={() => flashView === n.key && setFlashView(null)}
          >
            {n.key === "projects" && (
              <MProjectsPage
                projects={projects}
                onChanged={load}
                routeProjectId={chatIds.projectId}
                routeSessionCc={chatIds.sessionCc}
                routeDetailPid={chatIds.detailPid}
                syncRoute={syncChatRoute}
              />
            )}
            {n.key === "messages" && (
              <MMessagesPage status={status} records={records} onChanged={load} />
            )}
            {n.key === "packs" && <MPacksPage projects={projects} onChanged={load} />}
            {n.key === "settings" && (
              <MSettingsPage
                status={status}
                onChanged={load}
                route={settingsRoute}
                active={view === "settings"}
              />
            )}
            {n.key === "schedules" && <MSchedulesPage />}
            {n.key === "sites" && <MSitesPage />}
            {n.key === "machines" && <MMachinesPage active={view === "machines"} />}
          </div>
        ))}
        </Suspense>
      </main>

      {/* 新建项目弹卡(一级动作 tab 与树底入口共用;senders 从项目列表派生) */}
      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        projects={projects.map((p) => ({ id: p.id, name: p.name }))}
        currentPid={chatIds.projectId}
      />
      <NewProjectDialog
        open={newProjOpen}
        onClose={() => setNewProjOpen(false)}
        senders={[...new Set(projects.map((p) => p.sender))]}
      />

      {/* 移动端「更多」弹层:消息/站点/设置从底栏唤起(2026-12-07 起消息收在这里);模型已并入设置 */}
      <div className="lg:hidden">
        <Sheet open={moreOpen} onClose={() => setMoreOpen(false)} label="更多视图"
          className="p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))]">
            <div className="mb-2 flex items-center px-1">
              <span className="text-xs font-medium text-muted-foreground">更多</span>
              <button
                className="ml-auto rounded p-1.5 text-muted-foreground"
                onClick={() => setMoreOpen(false)}
                aria-label="关闭"
              >
                <X className="size-4" />
              </button>
            </div>
            {MORE_VIEWS.map((k) => {
              const n = NAV.find((x) => x.key === k)!
              const Icon = n.icon
              return (
                <button
                  key={k}
                  onClick={() => switchView(k)}
                  className={cn(
                    "flex min-h-12 w-full items-center gap-3 rounded-lg px-3 text-sm transition-colors",
                    view === k ? "text-primary" : "text-foreground/80 active:bg-muted"
                  )}
                >
                  <Icon className="size-4.5" strokeWidth={1.75} />
                  <span className="font-medium">{n.label}</span>
                  {view === k && (
                    <span className="ml-auto text-[11px] text-muted-foreground">当前</span>
                  )}
                </button>
              )
            })}
          <p className="px-3 pt-1 text-[10px] text-muted-foreground/60">
            build {__BUILD_TIME__}
          </p>
        </Sheet>
      </div>

      {/* 移动端底部 tab:项目/自动/插件 3 格 + 更多,共 4 格;拇指区,safe-area 撑底 */}
      <nav className="fixed inset-x-0 bottom-0 z-30 flex border-t border-border bg-card/95 backdrop-blur pb-[env(safe-area-inset-bottom)] lg:hidden">
        {TAB_BAR.map((k) => {
          const n = NAV.find((x) => x.key === k)!
          const Icon = n.icon
          const active = view === k
          return (
            <button
              key={k}
              onClick={() => switchView(k)}
              className={cn(
                "flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5",
                active ? "text-primary" : "text-muted-foreground active:text-foreground"
              )}
            >
              <Icon className="size-5" strokeWidth={active ? 2 : 1.75} />
              <span className="text-[10px] leading-none">{n.label}</span>
            </button>
          )
        })}
        <button
          onClick={() => setMoreOpen((v) => !v)}
          className={cn(
            "flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5",
            moreOpen || MORE_VIEWS.includes(view)
              ? "text-primary"
              : "text-muted-foreground active:text-foreground"
          )}
        >
          <MoreHorizontal className="size-5" strokeWidth={moreOpen ? 2 : 1.75} />
          <span className="text-[10px] leading-none">更多</span>
        </button>
      </nav>
    </div>
  )
}

/** 左栏 tab 行(六定稿:项目/消息在上;项目行带树区折叠 chevron) */
function NavBtn({
  n,
  active,
  onClick,
  chevron,
}: {
  n: { key: View; label: string; icon: typeof ChevronDown }
  active: boolean
  onClick: () => void
  /** 项目行专用:树区展开态(箭头朝下);收起时 -rotate-90 朝右 */
  chevron?: boolean
}) {
  const Icon = n.icon
  return (
    <button
      onClick={onClick}
      title={chevron !== undefined ? (chevron ? "收起项目树" : "展开项目树") : undefined}
      className={cn(
        "relative flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
        active
          ? "bg-sidebar-active font-medium text-sidebar-foreground"
          : "text-sidebar-muted hover:bg-sidebar-active/50 hover:text-sidebar-foreground"
      )}
    >
      {active && (
        <motion.span
          layoutId={chevron === undefined ? "ogw-nav-active" : undefined}
          className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-grow/90"
          transition={{ type: "spring", stiffness: 500, damping: 40 }}
        />
      )}
      <Icon className="size-4" strokeWidth={1.75} />
      {n.label}
      {chevron !== undefined && (
        <ChevronDown
          className={cn(
            "ml-auto size-3.5 shrink-0 text-sidebar-muted/70 transition-transform duration-200",
            !chevron && "-rotate-90"
          )}
          strokeWidth={1.75}
        />
      )}
    </button>
  )
}

function Mark({ dark = false }: { dark?: boolean }) {
  return (
    <div
      className={cn(
        "flex size-8 items-center justify-center rounded-md text-sm font-bold",
        dark ? "bg-primary text-primary-foreground" : "bg-primary/10 text-primary"
      )}
    >
      微
    </div>
  )
}

export function fmtUptime(sec: number): string {
  if (sec < 3600) return `${Math.round(sec / 60)} 分钟`
  if (sec < 86400) return `${Math.round(sec / 3600)} 小时`
  return `${Math.round(sec / 86400)} 天`
}
