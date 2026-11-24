import { useState } from "react"
import { ChevronDown, FolderClosed, Sparkles } from "lucide-react"
import { FilePanel } from "@/pages/FilePanel"
import type { PackDetail, PackMember } from "@/lib/packsApi"
import type { Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import { packFileSource, usePacksCatalog } from "./shared"

/** 插件页·移动版:目录改单列卡片纵排,详情改纵向折叠区(分区可点收起),
 *  触控目标≥40px、hover→点按(active)、长文本 break-all;逻辑全在 shared。 */
export function PacksMobile({
  projects,
  onChanged,
}: {
  projects: Project[]
  onChanged: () => void
}) {
  const ctl = usePacksCatalog(onChanged)

  return (
    <div className="space-y-4">
      <header className="space-y-2.5 border-b border-border pb-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">
            插件 <span className="text-xs font-normal text-muted-foreground">plugin</span>
          </h1>
          <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
            可插拔的能力套件,按项目开通,微信里用 #包名 唤醒
          </p>
        </div>
        {projects.length > 0 && (
          <select
            aria-label="管理项目"
            className="h-10 w-full rounded-lg border border-input bg-card px-2 text-[13px]"
            value={ctl.projectId ?? ""}
            onChange={(e) => ctl.setProjectId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">选择管理项目…</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        )}
      </header>

      {ctl.catalog.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border px-4 py-12 text-center text-[13px] leading-relaxed text-muted-foreground">
          目录为空;把包放进服务端 packs/ 目录即在「技能包」出现
        </div>
      ) : (
        <div className="space-y-3">
          {ctl.catalog.map((p) => {
            const on = ctl.owned.includes(p.name)
            return (
              <div
                key={p.name}
                className={cn(
                  "rounded-lg border bg-card p-3 transition-colors",
                  on ? "border-primary/50" : "border-border"
                )}
              >
                {/* 标题行:整行点按展开详情,双行标题(名称+包名)保证触控高度 */}
                <button
                  className="flex min-h-10 w-full items-center gap-2 text-left"
                  onClick={() => ctl.openDetail(p.name)}
                >
                  <Sparkles className="size-4 shrink-0 text-primary" strokeWidth={1.75} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{p.title}</span>
                    <span className="block break-all font-mono text-[10px] leading-tight text-muted-foreground">
                      {p.name}
                    </span>
                  </span>
                  <ChevronDown
                    className={cn(
                      "size-4 shrink-0 text-muted-foreground/60 transition-transform duration-200",
                      ctl.detail?.name === p.name ? "" : "-rotate-90"
                    )}
                  />
                </button>
                {p.keywords.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {p.keywords.map((k) => (
                      <span
                        key={k}
                        className="max-w-full truncate rounded-sm bg-muted px-1.5 py-px text-[11px] text-muted-foreground"
                      >
                        {k}
                      </span>
                    ))}
                  </div>
                )}
                {ctl.detail?.name === p.name && (
                  <PackDetailView
                    detail={ctl.detail}
                    openSkill={ctl.openSkill}
                    setOpenSkill={ctl.setOpenSkill}
                    onBrowseFiles={ctl.setFilesPack}
                  />
                )}
                <div className="mt-3 flex items-center justify-between gap-2">
                  <span className="text-[11px] text-muted-foreground">
                    {p.always_on ? "常驻挂载" : "按需唤醒"}
                  </span>
                  {ctl.projectId != null && (
                    <button
                      onClick={() => void ctl.toggle(p)}
                      className={cn(
                        "min-h-10 shrink-0 rounded-md border px-3 text-xs transition-colors",
                        on
                          ? "border-primary/40 bg-primary/10 text-primary"
                          : "border-border text-muted-foreground active:border-primary/40 active:text-primary"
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

      {/* 文件浏览:FilePanel 手机形态自带全屏覆盖(带关闭),逻辑同桌面 */}
      {ctl.filesPack && (
        <FilePanel
          key={ctl.filesPack}
          source={packFileSource(ctl.filesPack)}
          onClose={() => ctl.setFilesPack(null)}
        />
      )}
    </div>
  )
}


/** 插件详情·移动版:纵向折叠区——manifest 元信息逐行折行,四分区各自可点收起;
 * 技能项点按展开 SKILL.md 正文预览(展开态在 shared,收起态为本视图局部)。 */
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
  // 分区收起态:key 为分区标识,收起的进 Set
  const [closed, setClosed] = useState<Set<string>>(new Set())
  const toggleSection = (key: string) =>
    setClosed((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  const sections: {
    key: string
    title: string
    tech: string
    items: PackMember[]
    expandable?: boolean
  }[] = [
    { key: "agents", title: "专家", tech: "agent", items: detail.agents },
    { key: "skills", title: "技能", tech: "skill", items: detail.skills, expandable: true },
    { key: "commands", title: "指令", tech: "command", items: detail.commands },
    { key: "connectors", title: "连接器", tech: "mcp", items: detail.connectors ?? [] },
  ]

  return (
    <div className="mt-3 space-y-2 rounded-lg border border-border bg-muted/20 p-2.5">
      <div className="space-y-0.5 break-all text-[11px] leading-relaxed text-muted-foreground">
        <span className="font-mono">{detail.name}</span>
        {detail.version && <span> v{detail.version}</span>}
        {detail.description && <span> · {detail.description}</span>}
        {detail.has_hooks && (
          <span className="ml-1 rounded-sm bg-muted px-1.5 py-px text-[10px]">含钩子 hooks</span>
        )}
      </div>
      {sections.map((s) => {
        const open = !closed.has(s.key)
        return (
          <div key={s.key} className="rounded-md border border-border/60">
            {/* 分区头:整条点按收起/展开 */}
            <button
              className="flex min-h-10 w-full items-center gap-1.5 px-2.5 text-left"
              onClick={() => toggleSection(s.key)}
            >
              <ChevronDown
                className={cn(
                  "size-3.5 shrink-0 text-muted-foreground/60 transition-transform duration-200",
                  open ? "" : "-rotate-90"
                )}
              />
              <span className="text-[11px] font-medium">{s.title}</span>
              <span className="font-mono text-[10px] font-normal text-muted-foreground/70">
                {s.tech}
              </span>
              <span className="ml-auto shrink-0 text-[10px] text-muted-foreground">
                {s.items.length ? `${s.items.length}` : "暂无"}
              </span>
            </button>
            {open &&
              (s.items.length === 0 ? (
                <p className="px-2.5 pb-2 text-[11px] text-muted-foreground/60">—</p>
              ) : (
                <div className="space-y-0.5 px-2 pb-2">
                  {s.items.map((m) => (
                    <div key={m.name}>
                      <button
                        className="flex min-h-10 w-full flex-wrap items-baseline gap-x-1.5 rounded-sm px-1 text-left text-xs active:bg-muted"
                        onClick={() =>
                          s.expandable && setOpenSkill(openSkill === m.name ? null : m.name)
                        }
                      >
                        <span className="break-all font-medium">{m.name}</span>
                        <span className="min-w-0 flex-1 break-all text-[11px] leading-relaxed text-muted-foreground">
                          {m.description || "—"}
                        </span>
                      </button>
                      {s.expandable && openSkill === m.name && m.body && (
                        <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-muted/40 p-2.5 font-mono text-[11px] leading-relaxed">
                          {m.body}
                        </pre>
                      )}
                    </div>
                  ))}
                </div>
              ))}
          </div>
        )
      })}
      <button
        onClick={() => onBrowseFiles(detail.name)}
        className="inline-flex min-h-10 items-center gap-1.5 rounded-md border border-border px-3 text-[11px] text-muted-foreground active:border-primary/40 active:text-primary"
      >
        <FolderClosed className="size-3.5" />
        浏览文件
      </button>
    </div>
  )
}
