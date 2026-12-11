/** 文件栏/仓库面板移动版:全屏抽屉(带关闭,弹出即用),工具条收底部;
 *  纵向堆叠、触控目标≥40px、长文本 truncate/break-all、hover→点按(active)。
 *  逻辑全在 ./shared(useFilePanel / useGitPane),此处只做渲染。 */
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

/** 文件栏移动版:顶部 tab + 关闭,主体浏览/预览,操作按钮全收底部工具条。 */
export function FilePanelMobile({ source, onClose, pendingOpen, pendingDiff }: FilePanelProps) {
  const fp = useFilePanel(source)
  // 搜索框开合(与 Desktop 同款本地 UI 态):导航行换输入框,Esc/× 收起清词
  const [searchOpen, setSearchOpen] = useState(false)
  const closeSearch = () => {
    fp.clearSearch()
    setSearchOpen(false)
  }

  // 事件桥落点(B5,§5.2,与 Desktop 同款):chat 页下传的待跳转目标,
  // 挂载/变化即 openAt(源码态 + 滚到行 + 高亮;目标不存在走 msg 错误路径)。
  // fp.openAt 每渲染新建 identity,只随 pendingOpen 触发,不入 deps
  useEffect(() => {
    if (pendingOpen == null) return
    fp.openAt(pendingOpen.path, pendingOpen.line)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 见上注释
  }, [pendingOpen])

  // 事件桥落点(每轮更改长按/右键,与 Desktop 同款):侧栏大 diff
  useEffect(() => {
    if (pendingDiff == null) return
    void fp.openDiffFull(pendingDiff.rel, pendingDiff.sessionId, pendingDiff.turnNo, pendingDiff.abs)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 同上,identity 不稳
  }, [pendingDiff])
  return (
    <aside className="fixed inset-0 z-40 flex flex-col bg-background px-2 pb-[calc(0.5rem+env(safe-area-inset-bottom))] pt-[calc(0.75rem+env(safe-area-inset-top))]">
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
      {/* 顶条:tab(项目空间 [+ 仓库/站点/终端])+ 关闭;触控目标≥40px */}
      <div className="flex items-center gap-0.5 border-b border-border pb-1">
        <button
          onClick={() => fp.setTab("files")}
          className={cn(
            "flex h-10 items-center rounded-full px-3 text-xs transition-colors",
            fp.tab === "files"
              ? "font-medium text-foreground"
              : "text-muted-foreground active:bg-muted"
          )}
        >
          项目空间
        </button>
        {source?.projectId != null && !source.lockReason && (
          <button
            onClick={() => fp.setTab("git")}
            className={cn(
              "flex h-10 items-center rounded-full px-3 text-xs transition-colors",
              fp.tab === "git"
                ? "font-medium text-foreground"
                : "text-muted-foreground active:bg-muted"
            )}
          >
            仓库
          </button>
        )}
        {source?.projectId != null && (
          <button
            onClick={() => fp.setTab("sites")}
            className={cn(
              "flex h-10 items-center rounded-full px-3 text-xs transition-colors",
              fp.tab === "sites"
                ? "font-medium text-foreground"
                : "text-muted-foreground active:bg-muted"
            )}
          >
            站点
          </button>
        )}
        {source?.projectId != null && !source.lockReason && (
          <button
            onClick={() => fp.setTab("terminal")}
            className={cn(
              "flex h-10 items-center gap-0.5 rounded-full px-3 text-xs transition-colors",
              fp.tab === "terminal"
                ? "font-medium text-foreground"
                : "text-muted-foreground active:bg-muted"
            )}
          >
            <TerminalSquare className="size-3.5" strokeWidth={1.75} />
            终端
          </button>
        )}
        {onClose && (
          <button
            title="收起"
            aria-label="收起"
            onClick={onClose}
            className="ml-auto flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground"
          >
            <X className="size-4.5" strokeWidth={1.75} />
          </button>
        )}
      </div>
      {fp.tab === "terminal" && source?.projectId != null ? (
        /* 终端 tab:全屏视图挂这里(fixed 层不占抽屉布局),X/退出回文件 tab */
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
        <GitPaneMobile projectId={source.projectId} onMsg={fp.setMsg} />
      ) : fp.tab === "sites" && source?.projectId != null ? (
        /* 站点面板:复用项目详情页的 SitesCard,自取数;外留白可滚动 */
        <div className="min-h-0 flex-1 overflow-y-auto py-2">
          <SitesCard projectId={source.projectId} />
        </div>
      ) : (
        <>
          {/* 导航行:预览态=返回+路径;浏览态=面包屑横向滑动 */}
          {fp.preview ? (
            <div className="flex items-center gap-1 px-1">
              <button
                onClick={() => fp.setPreview(null)}
                className="flex h-10 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] text-muted-foreground transition-colors active:bg-muted active:text-foreground"
              >
                <ArrowLeft className="size-3.5" /> 返回
              </button>
              <span
                className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted-foreground"
                title={fp.preview.path}
              >
                {fp.preview.path}
                {fp.preview.content.truncated && "(前64KB)"}
              </span>
              {fp.preview.content.encoding === "text" &&
                previewKind(fp.preview.path) != null &&
                !fp.editing && (
                  <div className="flex shrink-0 rounded-full bg-muted p-0.5 text-[10px]">
                    {(["preview", "source", "diff"] as const).map((m) => (
                      <button
                        key={m}
                        onClick={() => fp.setViewMode(m)}
                        className={cn(
                          "flex h-8 items-center rounded-full px-2.5 transition-colors",
                          fp.viewMode === m
                            ? "bg-background font-medium text-foreground shadow-sm"
                            : "text-muted-foreground active:bg-background/50",
                        )}
                      >
                        {m === "preview" ? "预览" : m === "source" ? "源码" : "Diff"}
                      </button>
                    ))}
                  </div>
                )}
            </div>
          ) : searchOpen ? (
            /* 搜索态:导航行整行换输入框(触控高度 40) */
            <div className="flex h-10 items-center gap-1 px-1 py-1.5">
              <Search className="size-4 shrink-0 text-muted-foreground/60" strokeWidth={1.75} />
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
                className="h-9 min-w-0 flex-1 rounded-md border border-input bg-transparent px-2 text-[13px] outline-none focus:border-primary/50"
              />
              <button
                aria-label="收起搜索"
                onClick={closeSearch}
                className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground active:bg-muted active:text-foreground"
              >
                <X className="size-4" strokeWidth={1.75} />
              </button>
            </div>
          ) : (
            <div className="flex h-10 items-center gap-0.5 px-1">
              <div className="scrollbar-none flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-[11px]">
                <button
                  className="flex h-10 shrink-0 items-center rounded px-1 text-muted-foreground active:text-foreground"
                  onClick={() => fp.setPath("")}
                >
                  根
                </button>
                {fp.crumbs.map((c, i) => (
                  <span key={i} className="flex shrink-0 items-center">
                    <ChevronRight className="size-2.5 text-muted-foreground/50" />
                    <button
                      className="flex h-10 items-center rounded px-1 text-muted-foreground active:text-foreground"
                      onClick={() => fp.setPath(fp.crumbs.slice(0, i + 1).join("/"))}
                    >
                      {c}
                    </button>
                  </span>
                ))}
              </div>
              {source?.search != null && (
                <button
                  aria-label="搜索文件"
                  title="搜索文件(跨目录)"
                  onClick={() => setSearchOpen(true)}
                  className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground active:bg-muted active:text-foreground"
                >
                  <Search className="size-4" strokeWidth={1.75} />
                </button>
              )}
            </div>
          )}

          {/* 主体:预览(文本可编辑/图片直显)或目录列表 */}
          {fp.preview ? (
            <div className="flex min-h-0 flex-1 flex-col">
              {fp.editing ? (
                <textarea
                  className="min-h-0 flex-1 resize-none rounded-md border border-input bg-transparent p-2 font-mono text-[15px] leading-relaxed outline-none focus:border-primary/50"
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
                <div key={e.name} className="flex items-center gap-0.5">
                  <button
                    className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-3 text-left transition-colors active:bg-muted"
                    onClick={() => (e.is_dir ? fp.setPath(fp.full(e.name)) : fp.open(e.name))}
                  >
                    {e.is_dir ? (
                      <FolderClosed className="size-4 shrink-0 text-primary/70" />
                    ) : (
                      <FileText className="size-4 shrink-0 text-muted-foreground" />
                    )}
                    <span className={cn("truncate text-[13px]", e.is_dir && "font-medium")}>
                      {e.name}
                    </span>
                  </button>
                  {source?.remove != null && (
                    <MIconBtn title="删除" danger onClick={() => void fp.remove(e.name, e.is_dir)}>
                      <Trash2 className="size-4" strokeWidth={1.75} />
                    </MIconBtn>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* 底部工具条:浏览态=上传/新建/刷新;预览态=编辑(或保存+取消)/删除 */}
          <div className="flex items-center gap-0.5 border-t border-border pt-1.5">
            {fp.preview ? (
              fp.preview.content.encoding === "text" ? (
                fp.editing ? (
                  <>
                    <MIconBtn title="保存" onClick={() => void fp.save()}>
                      <Pencil className="size-4 text-primary" strokeWidth={1.75} />
                    </MIconBtn>
                    <button
                      className="h-10 rounded-full px-3 text-xs text-muted-foreground transition-colors active:bg-muted active:text-foreground"
                      onClick={() => fp.setEditing(false)}
                    >
                      取消
                    </button>
                  </>
                ) : (
                  <>
                    {previewKind(fp.preview.path) != null && (
                      <MIconBtn
                        title="全屏预览(宽屏 HTML 的正确打开方式)"
                        onClick={() => fp.setFsOpen(true)}
                      >
                        <Maximize2 className="size-4" strokeWidth={1.75} />
                      </MIconBtn>
                    )}
                    <MIconBtn title="编辑" onClick={fp.startEdit}>
                      <Pencil className="size-4" strokeWidth={1.75} />
                    </MIconBtn>
                    <MIconBtn
                      title="删除"
                      danger
                      onClick={() => void fp.remove(fp.preview!.path.split("/").pop()!, false)}
                    >
                      <Trash2 className="size-4" strokeWidth={1.75} />
                    </MIconBtn>
                  </>
                )
              ) : (
                <>
                  {fp.preview.content.encoding === "image" && (
                    <MIconBtn title="放大看图" onClick={() => fp.setFsOpen(true)}>
                      <Maximize2 className="size-4" strokeWidth={1.75} />
                    </MIconBtn>
                  )}
                  <MIconBtn
                    title="删除"
                    danger
                    onClick={() => void fp.remove(fp.preview!.path.split("/").pop()!, false)}
                  >
                    <Trash2 className="size-4" strokeWidth={1.75} />
                  </MIconBtn>
                </>
              )
            ) : (
              <>
                {source?.upload != null && (
                  <MIconBtn title="上传" onClick={() => fp.fileInput.current?.click()}>
                    <Upload className="size-4" strokeWidth={1.75} />
                  </MIconBtn>
                )}
                {source?.mkdir != null && (
                  <MIconBtn title="新建目录" onClick={fp.newFolder}>
                    <FolderPlus className="size-4" strokeWidth={1.75} />
                  </MIconBtn>
                )}
                <MIconBtn title="新建文件" onClick={fp.newFile}>
                  <FilePlus2 className="size-4" strokeWidth={1.75} />
                </MIconBtn>
                <MIconBtn title="刷新" onClick={fp.load}>
                  <RefreshCw className="size-4" strokeWidth={1.75} />
                </MIconBtn>
              </>
            )}
          </div>
        </>
      )}
      {/* 分支外共用:文件/仓库两 tab 的反馈都走这里(仓库 tab 的提交/推送回执) */}
      {fp.msg && (
        <p
          className={cn(
            "px-2 pb-0.5 text-[11px] leading-relaxed",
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

/** 仓库面板移动版:分支信息与操作纵向堆叠;放弃按钮常驻可见(不依赖 hover);
 *  勾选框外扩命中区,提交条 sticky 底部、按钮触控≥40px。 */
export function GitPaneMobile({ projectId, onMsg }: GitPaneProps) {
  const g = useGitPane(projectId, onMsg)

  if (g.status && !g.status.is_repo) {
    const nested = nestedRootShort(g.status)
    return (
      <p className="px-1 py-6 text-center text-xs leading-relaxed text-muted-foreground">
        {nested ? (
          <>
            本项目目录嵌在外层仓库里
            <span className="mx-1 break-all font-mono text-[10px] text-muted-foreground/70">
              {nested}
            </span>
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
      {/* 分支区:仓库选择(多仓才出)+ 分支信息 + 同步按钮,纵向堆叠 */}
      {g.repos.length > 1 && (
        <select
          value={g.repo}
          onChange={(e) => g.setRepo(e.target.value)}
          title="选择仓库"
          className="h-10 w-full shrink-0 rounded-md bg-muted/50 px-2 text-xs font-medium text-foreground outline-none"
        >
          {g.repos.map((r) => (
            <option key={r.path} value={r.path}>
              {r.name}
            </option>
          ))}
        </select>
      )}
      <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        <span className="min-w-0 flex-1 truncate font-medium text-foreground">
          {g.status?.branch || "…"}
        </span>
        {(g.status?.ahead ?? 0) > 0 && (
          <span className="shrink-0 text-green-600 dark:text-green-400">↑{g.status!.ahead}</span>
        )}
        {(g.status?.behind ?? 0) > 0 && (
          <span className="shrink-0 text-blue-600 dark:text-blue-400">↓{g.status!.behind}</span>
        )}
      </div>
      <div className="flex items-center gap-0.5">
        <button
          title="拉取(pull --ff-only)"
          disabled={g.busy}
          onClick={() => void g.sync("pull")}
          className="flex size-10 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground disabled:opacity-40"
        >
          <ArrowDownUp className="size-4 rotate-180" strokeWidth={1.75} />
        </button>
        <button
          title="推送(push)"
          disabled={g.busy}
          onClick={() => void g.sync("push")}
          className="flex size-10 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground disabled:opacity-40"
        >
          <ArrowDownUp className="size-4" strokeWidth={1.75} />
        </button>
        <button
          title="刷新"
          onClick={g.load}
          className="ml-auto flex size-10 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground"
        >
          <RefreshCw className="size-4" strokeWidth={1.75} />
        </button>
      </div>

      {/* 改动清单:圈选 → 提交/放弃;点行看 diff;放弃常驻可见 */}
      {g.status?.entries.length ? (
        <div className="space-y-0.5">
          {g.status.entries.map((e) => (
            <div key={e.path}>
              <div
                className={cn(
                  "flex items-center gap-1 rounded-md px-1 py-0.5 transition-colors",
                  g.diffOf === e.path ? "bg-muted" : "active:bg-muted/50"
                )}
              >
                {/* 勾选:负外边距把命中区扩到 ~40px */}
                <button
                  onClick={() => g.toggle(e.path)}
                  className="-m-2 flex size-9 shrink-0 items-center justify-center"
                >
                  <span
                    className={cn(
                      "flex size-5 items-center justify-center rounded border transition-colors",
                      g.selected.has(e.path)
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border"
                    )}
                  >
                    {g.selected.has(e.path) && <Check className="size-3" strokeWidth={3} />}
                  </span>
                </button>
                <button
                  onClick={() => g.openDiff(e)}
                  className="flex min-w-0 flex-1 items-center gap-1.5 py-2.5 text-left text-[13px]"
                >
                  <span
                    className={cn(
                      "w-3 shrink-0 font-mono text-[10px] font-bold",
                      MARK_STYLE[e.mark] ?? ""
                    )}
                  >
                    {markBadge(e.mark)}
                  </span>
                  <span className="truncate text-foreground/80">{e.path}</span>
                </button>
                <button
                  title="放弃此文件改动"
                  disabled={g.busy}
                  onClick={() => void g.discard([e.path])}
                  className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground/60 transition-colors active:bg-destructive/10 active:text-destructive disabled:opacity-40"
                >
                  <X className="size-4" strokeWidth={2} />
                </button>
              </div>
              {g.diffOf === e.path && (
                <div className="px-1 pb-1.5">
                  {e.mark === "?" ? (
                    <p className="rounded-md border border-dashed border-border px-2 py-1.5 text-[11px] leading-relaxed text-muted-foreground">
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

      {/* 提交条:圈选若干或全留空(smart commit 全量);移动无 Enter 提交,点按按钮 */}
      <div className="sticky bottom-0 mt-auto flex items-end gap-1.5 border-t border-border bg-background/95 pt-2 pb-1">
        <textarea
          value={g.msgDraft}
          onChange={(e) => g.setMsgDraft(e.target.value)}
          rows={1}
          placeholder={
            g.selected.size ? `提交勾选的 ${g.selected.size} 个文件…` : "提交信息(空勾选=全部改动)"
          }
          className="max-h-24 min-h-10 flex-1 resize-none rounded-md border border-input bg-card px-2 py-2 text-[15px] outline-none focus:border-primary/50"
        />
        <button
          title="提交"
          disabled={g.busy || !g.status?.entries.length}
          onClick={() => void g.commit()}
          className="flex size-10 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground transition-colors active:bg-primary/90 disabled:opacity-40"
        >
          <Check className="size-4.5" strokeWidth={2} />
        </button>
        <button
          title="放弃勾选的改动"
          disabled={g.busy || !g.selected.size}
          onClick={() => void g.discard([...g.selected])}
          className="flex size-10 shrink-0 items-center justify-center rounded-md border border-input text-muted-foreground transition-colors active:border-destructive/50 active:text-destructive disabled:opacity-40"
        >
          <Undo2 className="size-4" strokeWidth={1.75} />
        </button>
      </div>
    </div>
  )
}

/** 移动图标按钮:圆形触控位(≥40px),hover 语义换 active 点按反馈。 */
function MIconBtn({
  title,
  onClick,
  disabled,
  danger,
  children,
}: {
  title: string
  onClick: () => void
  disabled?: boolean
  danger?: boolean
  children: React.ReactNode
}) {
  return (
    <button
      title={title}
      aria-label={title}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground disabled:opacity-40",
        danger && "active:bg-destructive/10 active:text-destructive"
      )}
    >
      {children}
    </button>
  )
}
