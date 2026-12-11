/** 文件栏/仓库面板桌面版:右侧窄侧栏(默认 w-72,左缘可拖宽)+ hover 增强与
 *  group-hover 快捷位。逻辑全在 ./shared(useFilePanel / useGitPane),此处只做渲染。 */
import {
  ArrowDownUp,
  ArrowLeft,
  Check,
  ChevronRight,
  FilePlus2,
  FileText,
  FolderClosed,
  FolderPlus,
  Maximize2,
  Pencil,
  RefreshCw,
  Search,
  TerminalSquare,
  Trash2,
  Undo2,
  Upload,
  X,
} from "lucide-react"
import { lazy, Suspense, useEffect, useState } from "react"
// 12-05 审计修复:xterm 全家 324KB(主 chunk 15.7%)静态进首屏,却只服务低频
// 终端覆盖层——懒加载,打开覆盖层才拉 chunk
const TerminalView = lazy(() =>
  import("@/components/TerminalView").then((m) => ({ default: m.TerminalView })),
)
import { panelHandleCls, usePanelWidth } from "@/hooks/usePanelWidth"
import { SitesCard } from "@/features/site/SitesCard"
import { cn } from "@/lib/utils"
import {
  DiffView,
  FileFullscreenPreview,
  ImageFullscreen,
  FilePreviewBody,
  MARK_STYLE,
  SearchResultsList,
  fmtSize,
  markBadge,
  nestedRootShort,
  previewKind,
  useFilePanel,
  useGitPane,
  type FilePanelProps,
  type GitPaneProps,
} from "./shared"

/** 文件栏桌面版:宿主页 flex 行尾的窄侧栏;tab 条(文件 [+ 仓库])+ 浏览/预览。
 *  侧栏宽度可拖(左缘把手,288~640px,localStorage 记忆)——文件名与
 *  源码行太宽截断的解法(2026-12-04 用户实报)。 */
export function FilePanelDesktop({ source, onClose, pendingOpen, pendingDiff }: FilePanelProps) {
  const fp = useFilePanel(source)
  const panel = usePanelWidth({
    storageKey: "ogw_filepanel_w", def: 288, min: 288, max: 640, anchor: "right",
  })
  // 搜索框开合(本地 UI 态):点图标展开,Esc/× 收起并清词;query 非空时
  // 列表区换 SearchResultsList(目录浏览暂避,清词即回)
  const [searchOpen, setSearchOpen] = useState(false)
  const closeSearch = () => {
    fp.clearSearch()
    setSearchOpen(false)
  }

  // 事件桥落点(B5,§5.2):chat 页下传的待跳转目标,挂载/变化即 openAt
  // (拉文件 → 源码态 → 滚到行居中 + 高亮;文件已删/改名走 msg 错误路径
  // 不炸)。fp.openAt 每渲染新建 identity,只随 pendingOpen 触发,不入 deps
  useEffect(() => {
    if (pendingOpen == null) return
    fp.openAt(pendingOpen.path, pendingOpen.line)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 见上注释
  }, [pendingOpen])

  // 事件桥落点(每轮更改右键):挂载/变化即 openDiffFull——侧栏大 diff
  useEffect(() => {
    if (pendingDiff == null) return
    void fp.openDiffFull(pendingDiff.rel, pendingDiff.sessionId, pendingDiff.turnNo, pendingDiff.abs)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 同上,identity 不稳
  }, [pendingDiff])

  return (
    <aside
      className="relative flex shrink-0 flex-col border-l border-border pl-3"
      style={{ width: panel.width }}
    >
      {/* 左缘拖宽把手:拖动调宽,双击回默认 */}
      <div
        role="separator"
        aria-orientation="vertical"
        title="拖动调宽(双击复位)"
        {...panel.handleProps}
        className={panelHandleCls("right")}
      />
      <input
        ref={fp.fileInput}
        type="file"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) void fp.doUpload(f)
          e.target.value = ""
        }}
      />
      {/* tab 条(Codex 风):文件 [+ 仓库/站点] + 收起;仓库/站点 tab 只在项目工作区出 */}
      <div className="flex items-center gap-1 border-b border-border pb-1 text-[11px]">
        <button
          onClick={() => fp.setTab("files")}
          className={cn(
            "rounded-sm px-2 py-1 transition-colors",
            fp.tab === "files"
              ? "font-medium text-foreground"
              : "text-muted-foreground hover:text-foreground"
          )}
        >
          项目空间
        </button>
        {source?.projectId != null && !source.lockReason && (
          <button
            onClick={() => fp.setTab("git")}
            className={cn(
              "rounded-sm px-2 py-1 transition-colors",
              fp.tab === "git"
                ? "font-medium text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            仓库
          </button>
        )}
        {source?.projectId != null && (
          <button
            onClick={() => fp.setTab("sites")}
            className={cn(
              "rounded-sm px-2 py-1 transition-colors",
              fp.tab === "sites"
                ? "font-medium text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            站点
          </button>
        )}
        {source?.projectId != null && !source.lockReason && (
          <button
            onClick={() => fp.setTab("terminal")}
            title="项目工作区开终端(全屏,闲置 10 分钟回收)"
            className={cn(
              "flex items-center gap-0.5 rounded-sm px-2 py-1 transition-colors",
              fp.tab === "terminal"
                ? "font-medium text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            <TerminalSquare className="size-3" strokeWidth={1.75} />
            终端
          </button>
        )}
        {onClose && (
          <button
            title="收起"
            onClick={onClose}
            className="ml-auto rounded p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <X className="size-3" />
          </button>
        )}
      </div>
      {fp.tab === "terminal" && source?.projectId != null ? (
        /* 终端 tab:全屏视图挂这里(fixed 层不占侧栏布局),X/退出回文件 tab */
        <>
          <Suspense fallback={<p className="p-3 text-[11px] text-muted-foreground">终端组件加载中…</p>}>
          <TerminalView
            target={{ kind: "project", id: source.projectId }}
            onExit={() => fp.setTab("files")}
          />
          </Suspense>
          <p className="p-3 text-[11px] text-muted-foreground">终端已全屏打开,关闭后回到这里</p>
        </>
      ) : fp.tab === "git" && source?.projectId != null ? (
        <GitPaneDesktop projectId={source.projectId} onMsg={fp.setMsg} />
      ) : fp.tab === "sites" && source?.projectId != null ? (
        /* 站点面板:复用项目详情页的 SitesCard(列表/状态灯/探活/暂停/恢复/发布),自取数 */
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto py-2">
          <SitesCard projectId={source.projectId} />
        </div>
      ) : (
        <>
          {/* 工具行:面包屑(预览态换「返回」)+ 增改图标;搜索态整行换输入框 */}
          <div className="flex items-center gap-0.5 px-1 py-1.5">
            {fp.preview ? (
              <button
                className="flex items-center gap-1 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
                onClick={() => fp.setPreview(null)}
              >
                <ArrowLeft className="size-3" /> 返回
              </button>
            ) : searchOpen ? (
              <div className="flex min-w-0 flex-1 items-center gap-1">
                <Search className="size-3 shrink-0 text-muted-foreground/60" />
                <input
                  autoFocus
                  value={fp.query}
                  onChange={(e) => fp.setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault()
                      fp.runGrep()
                    } else if (e.key === "Escape") {
                      e.preventDefault()
                      closeSearch()
                    }
                  }}
                  placeholder={source?.grep ? "搜文件名,Enter 搜内容" : "搜文件名"}
                  className="min-w-0 flex-1 rounded-md border border-input bg-transparent px-1.5 py-0.5 text-[11px] outline-none focus:border-primary/50"
                />
                <IconBtn title="收起搜索" onClick={closeSearch}>
                  <X className="size-3" />
                </IconBtn>
              </div>
            ) : (
              <div className="scrollbar-none flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-[11px]">
                <button
                  className="shrink-0 text-muted-foreground hover:text-foreground"
                  onClick={() => fp.setPath("")}
                >
                  根
                </button>
                {fp.crumbs.map((c, i) => (
                  <span key={i} className="flex shrink-0 items-center">
                    <ChevronRight className="size-2.5 text-muted-foreground/50" />
                    <button
                      className="text-muted-foreground hover:text-foreground"
                      onClick={() => fp.setPath(fp.crumbs.slice(0, i + 1).join("/"))}
                    >
                      {c}
                    </button>
                  </span>
                ))}
              </div>
            )}
            <div className={cn("flex items-center gap-0.5", !fp.preview && !searchOpen && "ml-auto")}>
              {!fp.preview && !searchOpen && (
                <>
                  {source?.upload != null && (
                    <IconBtn title="上传" onClick={() => fp.fileInput.current?.click()}>
                      <Upload className="size-3" />
                    </IconBtn>
                  )}
                  {source?.mkdir != null && (
                    <IconBtn title="新建目录" onClick={fp.newFolder}>
                      <FolderPlus className="size-3" />
                    </IconBtn>
                  )}
                  <IconBtn title="新建文件" onClick={fp.newFile}>
                    <FilePlus2 className="size-3" />
                  </IconBtn>
                  <IconBtn title="刷新" onClick={fp.load}>
                    <RefreshCw className="size-3" />
                  </IconBtn>
                  {source?.search != null && (
                    <IconBtn title="搜索文件(跨目录)" onClick={() => setSearchOpen(true)}>
                      <Search className="size-3" />
                    </IconBtn>
                  )}
                </>
              )}
            </div>
          </div>

          {fp.preview ? (
            <div className="anim-slide-in flex min-h-0 flex-1 flex-col">
              <div className="flex items-center gap-1 px-2 py-1.5">
                <span
                  className="truncate font-mono text-[11px] text-muted-foreground"
                  title={fp.preview.path}
                  draggable
                  onDragStart={(ev) => {
                    ev.dataTransfer.effectAllowed = "copy"
                    const p = fp.preview?.path
                    if (p == null) return
                    ev.dataTransfer.setData(
                      "application/x-ogw-file-paths", JSON.stringify([{ path: p, dir: false }]))
                    ev.dataTransfer.setData("text/plain", p)
                  }}
                >
                  {fp.preview.path}
                  {fp.preview.content.truncated && "(前64KB)"}
                </span>
                <div className="ml-auto flex items-center gap-1">
                  {(fp.preview.content.encoding === "image" ||
                    (fp.preview.content.encoding === "text" &&
                      previewKind(fp.preview.path) != null)) &&
                    !fp.editing && (
                      <IconBtn
                        title={fp.preview.content.encoding === "image" ? "放大看图" : "全屏预览"}
                        onClick={() => fp.setFsOpen(true)}
                      >
                        <Maximize2 className="size-3" />
                      </IconBtn>
                    )}
                  {fp.preview.content.encoding === "text" &&
                    previewKind(fp.preview.path) != null &&
                    !fp.editing && (
                      <div className="mr-1 flex rounded-full bg-muted p-0.5 text-[10px]">
                        {(["preview", "source", "diff"] as const).map((m) => (
                          <button
                            key={m}
                            onClick={() => fp.setViewMode(m)}
                            className={cn(
                              "rounded-full px-2 py-0.5 transition-colors",
                              fp.viewMode === m
                                ? "bg-background font-medium text-foreground shadow-sm"
                                : "text-muted-foreground hover:text-foreground",
                            )}
                          >
                            {m === "preview" ? "预览" : m === "source" ? "源码" : "Diff"}
                          </button>
                        ))}
                      </div>
                    )}
                  {fp.preview.content.encoding === "text" &&
                    (fp.editing ? (
                      <>
                        <IconBtn title="保存" onClick={() => void fp.save()}>
                          <Pencil className="size-3 text-primary" />
                        </IconBtn>
                        <button
                          className="text-[11px] text-muted-foreground hover:text-foreground"
                          onClick={() => fp.setEditing(false)}
                        >
                          取消
                        </button>
                      </>
                    ) : (
                      <IconBtn title="编辑" onClick={fp.startEdit}>
                        <Pencil className="size-3" />
                      </IconBtn>
                    ))}
                  <IconBtn
                    title="删除"
                    onClick={() => void fp.remove(fp.preview!.path.split("/").pop()!, false)}
                  >
                    <Trash2 className="size-3" />
                  </IconBtn>
                </div>
              </div>
              {fp.editing ? (
                <textarea
                  className="min-h-0 flex-1 resize-none rounded-md border border-input bg-transparent p-2 font-mono text-[11px] outline-none focus:border-primary/50"
                  value={fp.draft}
                  onChange={(e) => fp.setDraft(e.target.value)}
                />
              ) : fp.preview.content.encoding === "image" ? (
                <div className="min-h-0 flex-1 overflow-auto p-2">
                  <img
                    src={fp.preview.content.content}
                    alt={fp.preview.path}
                    className="max-w-full rounded-md"
                  />
                </div>
              ) : fp.preview.content.encoding === "binary" ? (
                <p className="px-2 py-6 text-center text-[11px] text-muted-foreground">
                  二进制({fmtSize(fp.preview.content.size)}),不预览
                </p>
              ) : (
                <FilePreviewBody
                  path={fp.preview.path}
                  content={fp.preview.content.content}
                  viewMode={fp.viewMode}
                  diffText={fp.diffText}
                  diffHunks={fp.diffHunks}
                  diffPartial={fp.diffPartial}
                  diffLabel={fp.diffLabel}
                  projectId={source?.projectId}
                  highlight={fp.highlight}
                  syncTag={fp.fsOpen ? "fs" : "side"}
                />
              )}
            </div>
          ) : searchOpen && fp.query.trim() ? (
            <SearchResultsList
              fp={fp}
              onOpenDir={(p) => {
                fp.setPath(p)
                closeSearch()
              }}
            />
          ) : (
            <div className="min-h-0 flex-1 overflow-y-auto py-1">
              {fp.entries.length === 0 && (
                <p className="px-3 py-6 text-center text-[11px] text-muted-foreground">空目录</p>
              )}
              {fp.entries.map((e) => (
                <div
                  key={e.name}
                  className="group flex items-center gap-1.5 rounded-sm px-2 py-1 hover:bg-muted/50"
                  title="拖到输入框可引用(精准提示词:让 CC 直接读这个文件/浏览这个目录)"
                  draggable
                  onDragStart={(ev) => {
                    // 学 Orca:自定义 MIME 带路径数组,消费端(输入卡 drop)转引用
                    // chip;目录带 dir 标志(引用语义不同:LS 浏览而非 Read)。
                    // text/plain 兜底给不接受自定义类型的落点(如外部编辑器)
                    ev.dataTransfer.effectAllowed = "copy"
                    ev.dataTransfer.setData(
                      "application/x-ogw-file-paths",
                      JSON.stringify([{ path: fp.full(e.name), dir: e.is_dir }]))
                    ev.dataTransfer.setData("text/plain", fp.full(e.name))
                  }}
                >
                  <button
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    onClick={() => (e.is_dir ? fp.setPath(fp.full(e.name)) : fp.open(e.name))}
                  >
                    {e.is_dir ? (
                      <FolderClosed className="size-3.5 shrink-0 text-primary/70" />
                    ) : (
                      <FileText className="size-3.5 shrink-0 text-muted-foreground" />
                    )}
                    <span className={cn("truncate text-xs", e.is_dir && "font-medium")}>
                      {e.name}
                    </span>
                  </button>
                  <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/70 group-hover:hidden">
                    {e.is_dir ? "" : fmtSize(e.size)}
                  </span>
                  <button
                    className="hidden shrink-0 text-muted-foreground hover:text-destructive group-hover:block"
                    title="删除"
                    onClick={() => void fp.remove(e.name, e.is_dir)}
                  >
                    <Trash2 className="size-3" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </>
      )}
      {/* 分支外共用:文件/仓库两 tab 的反馈都走这里(仓库 tab 的提交/推送回执) */}
      {fp.msg && (
        <p
          className={cn(
            "px-2 pb-1 text-[11px]",
            fp.msg.startsWith("已") ? "text-muted-foreground" : "text-destructive"
          )}
        >
          {fp.msg}
        </p>
      )}
      {fp.fsOpen && fp.preview?.content.encoding === "image" ? (
        <ImageFullscreen
          src={fp.preview.content.content}
          alt={fp.preview.path}
          onClose={() => fp.setFsOpen(false)}
        />
      ) : fp.fsOpen && fp.preview ? (
        <FileFullscreenPreview
          path={fp.preview.path}
          content={fp.preview.content.content}
          viewMode={fp.viewMode}
          setViewMode={fp.setViewMode}
          diffText={fp.diffText}
          diffHunks={fp.diffHunks}
          diffPartial={fp.diffPartial}
          diffLabel={fp.diffLabel}
          projectId={source?.projectId}
          highlight={fp.highlight}
          onClose={() => fp.setFsOpen(false)}
        />
      ) : null}
    </aside>
  )
}

/** 仓库面板桌面版:分支行 + 改动清单(hover 出放弃)+ sticky 提交条(Enter 提交)。 */
export function GitPaneDesktop({ projectId, onMsg }: GitPaneProps) {
  const g = useGitPane(projectId, onMsg)

  if (g.status && !g.status.is_repo) {
    const nested = nestedRootShort(g.status)
    return (
      <p className="px-1 py-6 text-center text-xs leading-relaxed text-muted-foreground">
        {nested ? (
          <>
            本项目目录嵌在外层仓库里
            <span className="mx-1 font-mono text-[10px] text-muted-foreground/70">{nested}</span>
            ,它的改动被外层忽略、不会出现在这里。
            <br />
            子目录里的独立仓库请用「从 Git 导入」单独建项目跟踪。
          </>
        ) : (
          <>该项目不是 git 仓库——新建项目时选「从 Git 导入」即得仓库项目。</>
        )}
      </p>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto py-2">
      {/* 分支行:仓库选择(多仓才出)+ branch + ahead/behind + 同步 */}
      <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        {g.repos.length > 1 && (
          <select
            value={g.repo}
            onChange={(e) => g.setRepo(e.target.value)}
            title="选择仓库"
            className="max-w-32 shrink-0 rounded-sm bg-muted/50 px-1 py-0.5 font-medium text-foreground outline-none transition-colors hover:bg-muted"
          >
            {g.repos.map((r) => (
              <option key={r.path} value={r.path}>
                {r.name}
              </option>
            ))}
          </select>
        )}
        <span className="truncate font-medium text-foreground">{g.status?.branch || "…"}</span>
        {(g.status?.ahead ?? 0) > 0 && (
          <span className="text-green-600 dark:text-green-400">↑{g.status!.ahead}</span>
        )}
        {(g.status?.behind ?? 0) > 0 && (
          <span className="text-blue-600 dark:text-blue-400">↓{g.status!.behind}</span>
        )}
        <span className="ml-auto flex items-center gap-0.5">
          <button
            title="拉取(pull --ff-only)"
            disabled={g.busy}
            onClick={() => void g.sync("pull")}
            className="rounded p-1 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
          >
            <ArrowDownUp className="size-3.5 rotate-180" strokeWidth={1.75} />
          </button>
          <button
            title="推送(push)"
            disabled={g.busy}
            onClick={() => void g.sync("push")}
            className="rounded p-1 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
          >
            <ArrowDownUp className="size-3.5" strokeWidth={1.75} />
          </button>
          <button
            title="刷新"
            onClick={g.load}
            className="rounded p-1 transition-colors hover:bg-muted hover:text-foreground"
          >
            <RefreshCw className="size-3.5" strokeWidth={1.75} />
          </button>
        </span>
      </div>

      {/* 改动清单:圈选 → 提交/放弃;点行看 diff */}
      {g.status?.entries.length ? (
        <div className="space-y-0.5">
          {g.status.entries.map((e) => (
            <div key={e.path}>
              <div
                className={cn(
                  "group/ge flex items-center gap-1.5 rounded-md px-1.5 py-1.5 text-[12px] transition-colors",
                  g.diffOf === e.path ? "bg-muted" : "hover:bg-muted/50"
                )}
              >
                <button
                  onClick={() => g.toggle(e.path)}
                  className={cn(
                    "flex size-3.5 shrink-0 items-center justify-center rounded border transition-colors",
                    g.selected.has(e.path)
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-border hover:border-primary/50"
                  )}
                >
                  {g.selected.has(e.path) && <Check className="size-2.5" strokeWidth={3} />}
                </button>
                <button
                  onClick={() => g.openDiff(e)}
                  className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                >
                  <span
                    className={cn("w-3 shrink-0 font-mono text-[10px] font-bold", MARK_STYLE[e.mark] ?? "")}
                  >
                    {markBadge(e.mark)}
                  </span>
                  <span className="truncate text-foreground/80">{e.path}</span>
                </button>
                <button
                  title="放弃此文件改动"
                  disabled={g.busy}
                  onClick={() => void g.discard([e.path])}
                  className="hidden rounded p-0.5 text-muted-foreground/50 transition-colors hover:bg-destructive/10 hover:text-destructive group-hover/ge:block"
                >
                  <X className="size-3" strokeWidth={2} />
                </button>
              </div>
              {g.diffOf === e.path && (
                <div className="px-1 pb-1.5">
                  {e.mark === "?" ? (
                    <p className="rounded-md border border-dashed border-border px-2 py-1.5 text-[11px] text-muted-foreground">
                      新文件(未跟踪),提交后纳入仓库。
                    </p>
                  ) : (
                    <DiffView diff={g.diff} />
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        <p className="flex items-center justify-center gap-1.5 py-6 text-[11px] text-muted-foreground">
          <ChevronRight className="size-3" /> 工作区干净,没有待提交的改动
        </p>
      )}

      {/* 提交条:圈选若干或全留空(smart commit 全量) */}
      <div className="sticky bottom-0 mt-auto flex items-end gap-1.5 border-t border-border bg-background/95 pt-2 pb-1">
        <textarea
          value={g.msgDraft}
          onChange={(e) => g.setMsgDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void g.commit()
            }
          }}
          rows={1}
          placeholder={
            g.selected.size ? `提交勾选的 ${g.selected.size} 个文件…` : "提交信息(空勾选=全部改动)"
          }
          className="max-h-24 min-h-8 flex-1 resize-none rounded-md border border-input bg-card px-2 py-1.5 text-xs outline-none focus:border-primary/50"
        />
        <button
          title="提交"
          disabled={g.busy || !g.status?.entries.length}
          onClick={() => void g.commit()}
          className="flex size-8 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-40"
        >
          <Check className="size-4" strokeWidth={2} />
        </button>
        <button
          title="放弃勾选的改动"
          disabled={g.busy || !g.selected.size}
          onClick={() => void g.discard([...g.selected])}
          className="flex size-8 shrink-0 items-center justify-center rounded-md border border-input text-muted-foreground transition-colors hover:border-destructive/50 hover:text-destructive disabled:opacity-40"
        >
          <Undo2 className="size-3.5" strokeWidth={1.75} />
        </button>
      </div>
    </div>
  )
}

/** 桌面图标按钮(工具行/预览头部):紧凑 + hover 反馈。 */
function IconBtn({
  title,
  onClick,
  children,
}: {
  title: string
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      title={title}
      onClick={onClick}
      className="rounded p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
    >
      {children}
    </button>
  )
}
