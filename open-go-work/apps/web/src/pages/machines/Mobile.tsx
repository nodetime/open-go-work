/** 机器页·移动版:列表一屏一卡,点开进详情(带返回);触控目标不小于 40px;逻辑在 shared。 */
import { useState } from "react"
import { ChevronLeft, ChevronRight, Plus } from "lucide-react"
import { collectTags, filterByTags, toggleTag } from "@/lib/machineTags"
import { groupMachines, type Machine } from "@/lib/machines"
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

function Row({ m, now, onSelect }: { m: Machine; now: Date; onSelect: () => void }) {
  const b = machineBadges(m)
  return (
    <button onClick={onSelect} className="flex min-h-14 w-full items-center gap-2.5 px-1 py-2.5 text-left active:bg-muted/60">
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="truncate text-[14px] font-medium">{m.name}</span>
          <KindTag kind={m.kind} />
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
          <ToneBadge badge={b.state} />
          <MemoryAlert m={m} />
          {b.verdict && <ToneBadge badge={b.verdict} />}
          <span>{m.project_count} 项目</span>
          <span className="tabular-nums">{heartbeatText(m, now)}</span>
        </span>
        {machineSubline(m) && <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">{machineSubline(m)}</span>}
        <RowTags tags={m.tags} />
      </span>
      <ChevronRight className="size-4 shrink-0 text-muted-foreground/60" />
    </button>
  )
}

export function MachinesMobile({ active }: MachinesPageProps) {
  const { machines, err, reload } = useMachines(active)
  const now = useNow(active)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [enrollOpen, setEnrollOpen] = useState(false)
  const [tagFilter, setTagFilter] = useState<string[]>([])
  const tagOptions = collectTags(machines ?? [])
  const groups = groupMachines(filterByTags(machines ?? [], tagFilter))

  if (selectedId != null) {
    return (
      <div className="mx-auto w-full max-w-3xl space-y-3 p-3 pb-10">
        <button
          onClick={() => setSelectedId(null)}
          className="flex h-10 items-center gap-1 text-[13px] text-muted-foreground"
        >
          <ChevronLeft className="size-4" /> 机器列表
        </button>
        <MachineDetailPanel machineId={selectedId} now={now} onChanged={() => void reload()} />
      </div>
    )
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-3 p-3 pb-10">
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h1 className="text-lg font-semibold">机器</h1>
          <p className="text-xs text-muted-foreground">服务器自带,本机与远端经 open-workd 接入</p>
        </div>
        <button
          onClick={() => setEnrollOpen(true)}
          className="flex h-10 shrink-0 items-center gap-1 rounded-full border border-border px-3 text-[13px] active:bg-muted"
        >
          <Plus className="size-3.5" /> 接入
        </button>
      </header>

      {err && <p className="break-all rounded-lg bg-destructive/10 px-3 py-2.5 text-xs text-destructive">{err}</p>}

      {machines == null ? (
        <p className="py-10 text-center text-[13px] text-muted-foreground">加载中…</p>
      ) : (
        <div className="space-y-3">
          <TagFilterBar
          options={tagOptions}
          selected={tagFilter}
          onToggle={(tag) => setTagFilter((current) => toggleTag(current, tag))}
          onClear={() => setTagFilter([])}
        />
          {tagFilter.length > 0 && !groups.server && groups.local.length === 0 && groups.remote.length === 0 && (
          <p className="px-1 py-6 text-center text-[13px] text-muted-foreground">没有同时带有这些标签的机器</p>
        )}
          <div className="divide-y divide-border">
            {groups.server && <Row m={groups.server} now={now} onSelect={() => setSelectedId(groups.server!.id)} />}
          </div>
          <section>
            <h3 className="px-1 pb-1 text-[11px] font-medium tracking-wider text-muted-foreground">本机</h3>
            {groups.local.length === 0 ? (
              <p className="px-1 py-2 text-xs text-muted-foreground">暂无本机</p>
            ) : (
              <div className="divide-y divide-border">
                {groups.local.map((m) => (
                  <Row key={m.id} m={m} now={now} onSelect={() => setSelectedId(m.id)} />
                ))}
              </div>
            )}
          </section>
          <section>
            <h3 className="px-1 pb-1 text-[11px] font-medium tracking-wider text-muted-foreground">远端</h3>
            {groups.remote.length === 0 ? (
              <p className="px-1 py-2 text-xs text-muted-foreground">暂无远端机器</p>
            ) : (
              <div className="divide-y divide-border">
                {groups.remote.map((m) => (
                  <Row key={m.id} m={m} now={now} onSelect={() => setSelectedId(m.id)} />
                ))}
              </div>
            )}
          </section>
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
