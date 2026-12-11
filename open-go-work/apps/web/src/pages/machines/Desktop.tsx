/** 机器页·桌面版:左侧分组列表(服务器置顶 / 本机 / 远端),右侧详情;逻辑在 shared。 */
import { useState } from "react"
import { Plus } from "lucide-react"
import { collectTags, filterByTags, toggleTag } from "@/lib/machineTags"
import { groupMachines, type Machine } from "@/lib/machines"
import { cn } from "@/lib/utils"
import { EnrollDialog } from "./EnrollDialog"
import { RowTags, TagFilterBar } from "./TagChips"
import {
  KindTag,
  MachineDetailPanel,
  ToneBadge,
  heartbeatText,
  machineBadges,
  MemoryAlert,
  machineSubline,
  useMachines,
  useNow,
  type MachinesPageProps,
} from "./shared"

function Row({ m, now, selected, onSelect }: { m: Machine; now: Date; selected: boolean; onSelect: () => void }) {
  const b = machineBadges(m)
  return (
    <button
      onClick={onSelect}
      className={cn(
        "grid w-full grid-cols-[minmax(0,1.6fr)_auto_auto_auto_auto] items-center gap-3 rounded-lg px-3 py-2.5 text-left transition-colors",
        selected ? "bg-primary/10" : "hover:bg-muted/60",
      )}
    >
      <span className="min-w-0">
        <span className="flex items-center gap-2">
          <span className="truncate text-[13.5px] font-medium">{m.name}</span>
          <KindTag kind={m.kind} />
        </span>
        <span className="block truncate text-[11px] text-muted-foreground">{machineSubline(m) || " "}</span>
        <RowTags tags={m.tags} />
      </span>
      <span className="flex items-center gap-1.5">
        <MemoryAlert m={m} />
        <ToneBadge badge={b.state} />
      </span>
      <span className="w-16">{b.verdict ? <ToneBadge badge={b.verdict} /> : null}</span>
      <span className="w-12 text-right text-[12px] tabular-nums text-muted-foreground">{m.project_count} 项目</span>
      <span className="w-24 text-right text-[11px] tabular-nums text-muted-foreground">{heartbeatText(m, now)}</span>
    </button>
  )
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-0.5">
      <h3 className="px-3 pb-1 pt-2 text-[11px] font-medium tracking-wider text-muted-foreground">{title}</h3>
      {children}
    </section>
  )
}

export function MachinesDesktop({ active }: MachinesPageProps) {
  const { machines, err, reload } = useMachines(active)
  const now = useNow(active)
  const [selectedId, setSelectedId] = useState<string>("server")
  const [enrollOpen, setEnrollOpen] = useState(false)
  const [tagFilter, setTagFilter] = useState<string[]>([])
  const tagOptions = collectTags(machines ?? [])
  const groups = groupMachines(filterByTags(machines ?? [], tagFilter))

  return (
    <div className="space-y-6">
      <header className="flex items-center justify-between border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">机器</h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            纳管的执行机器:服务器自带,本机与远端通过 open-workd 接入
          </p>
        </div>
        <button
          onClick={() => setEnrollOpen(true)}
          className="flex h-8 items-center gap-1.5 rounded-full border border-border px-3.5 text-[13px] transition-colors hover:bg-muted"
        >
          <Plus className="size-3.5" /> 接入新机器
        </button>
      </header>

      {err && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">{err}</p>}

      {machines == null ? (
        <p className="py-10 text-center text-[13px] text-muted-foreground">加载中…</p>
      ) : (
        <div className="grid gap-8 xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
          <div className="min-w-0 space-y-3">
            <TagFilterBar
            options={tagOptions}
            selected={tagFilter}
            onToggle={(tag) => setTagFilter((current) => toggleTag(current, tag))}
            onClear={() => setTagFilter([])}
        />
            {tagFilter.length > 0 && !groups.server && groups.local.length === 0 && groups.remote.length === 0 && (
            <p className="px-1 py-6 text-center text-[13px] text-muted-foreground">没有同时带有这些标签的机器</p>
        )}
            {groups.server && (
              <Row m={groups.server} now={now} selected={selectedId === groups.server.id} onSelect={() => setSelectedId(groups.server!.id)} />
            )}
            <Group title="本机">
              {groups.local.length === 0 ? (
                <p className="px-3 py-2 text-xs text-muted-foreground">暂无本机</p>
              ) : (
                groups.local.map((m) => (
                  <Row key={m.id} m={m} now={now} selected={selectedId === m.id} onSelect={() => setSelectedId(m.id)} />
                ))
              )}
            </Group>
            <Group title="远端">
              {groups.remote.length === 0 ? (
                <p className="px-3 py-2 text-xs text-muted-foreground">暂无远端机器</p>
              ) : (
                groups.remote.map((m) => (
                  <Row key={m.id} m={m} now={now} selected={selectedId === m.id} onSelect={() => setSelectedId(m.id)} />
                ))
              )}
            </Group>
          </div>
          <div className="min-w-0 border-t border-border pt-5 xl:border-l xl:border-t-0 xl:pl-8 xl:pt-1">
            <MachineDetailPanel machineId={selectedId} now={now} onChanged={() => void reload()} />
          </div>
        </div>
      )}

      <EnrollDialog
        open={enrollOpen}
        onClose={() => setEnrollOpen(false)}
        onIssued={() => void reload()}
        onViewMachine={(id) => {
          setSelectedId(id)
          setEnrollOpen(false)
        }}
      />
    </div>
  )
}
