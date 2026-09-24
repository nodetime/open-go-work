import { useCallback, useEffect, useState } from "react"
import { fetchPackCatalog, grantPackToProject, revokePackFromProject, type SkillPack } from "@/lib/packsApi"
import { fetchProjectPacks } from "@/lib/packsApi"
import type { Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import {
  fetchPackDetail,
  type PackDetail,
  type PackMember,
} from "@/lib/packsApi"
import { ChevronDown, FolderClosed, Sparkles } from "lucide-react"
import { FilePanel, type FileSource } from "@/pages/FilePanel"
import {
  fetchPackFile,
  fetchPackFiles,
  mkdirPack,
  removePackEntry,
  savePackFile,
  uploadPackFile,
} from "@/lib/filesApi"


export function PacksPage({
  projects,
  onChanged,
}: {
  projects: Project[]
  onChanged: () => void
}) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [catalog, setCatalog] = useState<SkillPack[]>([])
  const [owned, setOwned] = useState<string[]>([])
  const [detail, setDetail] = useState<PackDetail | null>(null)
  const [openSkill, setOpenSkill] = useState<string | null>(null)
  // 文件侧边栏:点详情里的「浏览文件」拉起(与对话页同形态),X/切换收起
  const [filesPack, setFilesPack] = useState<string | null>(null)

  /** 点包卡片标题行:拉详情(再点收起)。 */
  function openDetail(name: string) {
    if (detail?.name === name) {
      setDetail(null)
      setOpenSkill(null)
      return
    }
    setDetail(null)
    setOpenSkill(null)
    fetchPackDetail(name)
      .then(setDetail)
      .catch(() => setDetail(null))
  }

  useEffect(() => {
    fetchPackCatalog().then(setCatalog).catch(() => {})
  }, [])

  const loadOwned = useCallback(() => {
    if (projectId == null) {
      setOwned([])
      return
    }
    fetchProjectPacks(projectId)
      .then((ps) => setOwned(ps.map((p) => p.name)))
      .catch(() => {})
  }, [projectId])

  useEffect(loadOwned, [loadOwned])

  async function toggle(pack: SkillPack) {
    if (projectId == null) return
    try {
      if (owned.includes(pack.name))
        await revokePackFromProject(projectId, pack.name)
      else await grantPackToProject(projectId, pack.name, false)
      loadOwned()
      onChanged()
    } catch {
      /* 401 由全局轮询兜底 */
    }
  }

  return (
    <div className="flex gap-4">
      <div className="min-w-0 flex-1 space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">
            插件 <span className="text-sm font-normal text-muted-foreground">plugin</span>
          </h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            可插拔的能力套件,按项目开通,微信里用 #包名 唤醒
          </p>
        </div>
        {projects.length > 0 && (
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            管理项目
            <select
              className="h-8 rounded-md border border-input bg-card px-2 text-xs"
              value={projectId ?? ""}
              onChange={(e) => setProjectId(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">选择项目…</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>

      {catalog.length === 0 ? (
        <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
          目录为空;把包放进服务端 packs/ 目录即在「技能包」出现
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          {catalog.map((p) => {
            const on = owned.includes(p.name)
            return (
              <div
                key={p.name}
                className={cn(
                  "rounded-md border bg-card p-4 transition-colors",
                  on ? "border-primary/50" : "border-border"
                )}
              >
                <button
                  className="flex w-full items-center gap-2 text-left"
                  onClick={() => openDetail(p.name)}
                  title="查看插件详情"
                >
                  <Sparkles className="size-4 shrink-0 text-primary" strokeWidth={1.75} />
                  <span className="font-medium">{p.title}</span>
                  <span className="font-mono text-[10px] text-muted-foreground">{p.name}</span>
                  <ChevronDown
                    className={cn(
                      "ml-auto size-3.5 shrink-0 text-muted-foreground/60 transition-transform duration-200",
                      detail?.name === p.name ? "" : "-rotate-90"
                    )}
                  />
                </button>
                {p.keywords.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {p.keywords.map((k) => (
                      <span
                        key={k}
                        className="rounded-sm bg-muted px-1.5 py-px text-[11px] text-muted-foreground"
                      >
                        {k}
                      </span>
                    ))}
                  </div>
                )}
                {detail?.name === p.name && (
                  <PackDetailView
                    detail={detail}
                    openSkill={openSkill}
                    setOpenSkill={setOpenSkill}
                    onBrowseFiles={setFilesPack}
                  />
                )}
                <div className="mt-3 flex items-center justify-between">
                  <span className="text-[11px] text-muted-foreground">
                    {p.always_on ? "常驻挂载" : "按需唤醒"}
                  </span>
                  {projectId != null && (
                    <button
                      onClick={() => toggle(p)}
                      className={cn(
                        "rounded-sm border px-2.5 py-1 text-[11px] transition-colors",
                        on
                          ? "border-primary/40 bg-primary/10 text-primary"
                          : "border-border text-muted-foreground hover:border-primary/40 hover:text-primary"
                      )}
                    >
                      {on ? "已开通 ✓" : "开通"}
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
      </div>
      {/* 文件侧边栏:同一套 FilePanel,root 锁当前浏览的插件目录 */}
      {filesPack && (
        <FilePanel
          key={filesPack}
          source={packFileSource(filesPack)}
          onClose={() => setFilesPack(null)}
        />
      )}
    </div>
  )
}


/** 插件详情:manifest + 三分结构(双术语:技能 Skill / 指令 Command / 专家 Agent);
 * 技能项可再展开 SKILL.md 正文预览。 */
function PackDetailView({
  detail,
  openSkill,
  setOpenSkill,
  onBrowseFiles,
}: {
  detail: PackDetail
  openSkill: string | null
  setOpenSkill: (v: string | null) => void
  onBrowseFiles: (name: string) => void
}) {
  const Section = ({
    title,
    tech,
    items,
    expandable,
  }: {
    title: string
    tech: string
    items: PackMember[]
    expandable?: boolean
  }) => (
    <div>
      <div className="mb-1 text-[11px] font-medium">
        {title}{" "}
        <span className="font-mono text-[10px] font-normal text-muted-foreground/70">{tech}</span>
        <span className="ml-1 text-[10px] font-normal text-muted-foreground">
          {items.length ? `${items.length}` : "暂无"}
        </span>
      </div>
      {items.length === 0 ? (
        <p className="text-[11px] text-muted-foreground/60">—</p>
      ) : (
        <div className="space-y-0.5">
          {items.map((m) => (
            <div key={m.name}>
              <button
                className="flex w-full items-baseline gap-1.5 rounded-sm px-1 py-0.5 text-left text-xs transition-colors hover:bg-muted/60"
                onClick={() => expandable && setOpenSkill(openSkill === m.name ? null : m.name)}
              >
                <span className="shrink-0 font-medium">{m.name}</span>
                <span className="truncate text-[11px] text-muted-foreground">
                  {m.description || "—"}
                </span>
              </button>
              {expandable && openSkill === m.name && m.body && (
                <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-muted/40 p-2.5 font-mono text-[11px] leading-relaxed">
                  {m.body}
                </pre>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
  return (
    <div className="mt-3 space-y-3 rounded-md border border-border bg-muted/20 p-3">
      <div className="flex flex-wrap items-baseline gap-2 text-[11px] text-muted-foreground">
        <span className="font-mono">{detail.name}</span>
        {detail.version && <span>v{detail.version}</span>}
        {detail.description && <span>· {detail.description}</span>}
        {detail.has_hooks && (
          <span className="rounded-sm bg-muted px-1.5 py-px text-[10px]">含钩子 hooks</span>
        )}
      </div>
      <Section title="专家" tech="agent" items={detail.agents} />
      <Section title="技能" tech="skill" items={detail.skills} expandable />
      <Section title="指令" tech="command" items={detail.commands} expandable />
      <Section title="连接器" tech="mcp" items={detail.connectors ?? []} />
      <div>
        <div className="mb-1 text-[11px] font-medium">
          文件{" "}
          <span className="font-mono text-[10px] font-normal text-muted-foreground/70">files</span>
        </div>
        <button
          onClick={() => onBrowseFiles(detail.name)}
          className="inline-flex items-center gap-1.5 rounded-sm border border-border px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary"
        >
          <FolderClosed className="size-3" />
          浏览文件(右侧栏)
        </button>
      </div>
    </div>
  )
}


/** 插件文件数据源:同一套 FilePanel UI,root 锁插件目录内。 */
function packFileSource(name: string): FileSource {
  return {
    files: (path: string) => fetchPackFiles(name, path),
    file: (path: string) => fetchPackFile(name, path),
    save: (path: string, content: string) => savePackFile(name, path, content),
    upload: (path: string, f: File) => uploadPackFile(name, path, f),
    mkdir: (path: string) => mkdirPack(name, path),
    remove: (path: string) => removePackEntry(name, path),
  }
}
