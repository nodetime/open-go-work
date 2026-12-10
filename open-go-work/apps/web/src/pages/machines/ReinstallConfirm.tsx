/** 「吊销并重装」的应用内确认:替代原生 confirm——能逐条列后果、跟站点同一套样式,
 *  并且焦点留在对话框体系内(焦点陷阱、Esc 关闭、默认聚焦安全选项「先不重装」)。 */
import { useId, useRef } from "react"
import { TriangleAlert } from "lucide-react"
import { useFocusTrap } from "@/hooks/useFocusTrap"
import { REINSTALL_EFFECTS } from "@/lib/enrollJob"
import { ActionButton } from "./enrollKit"

export interface ReinstallConfirmProps {
  machineName: string
  address: string
  busy: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function ReinstallConfirm({ machineName, address, busy, onConfirm, onCancel }: ReinstallConfirmProps) {
  const titleId = useId()
  const bodyId = useId()
  const safeRef = useRef<HTMLButtonElement>(null)
  const { ref: trapRef, onKeyDown: onTrapKeyDown } = useFocusTrap<HTMLDivElement>({ active: true, initialFocus: safeRef, onEscape: onCancel })

  return (
    // 盖住整张对话框卡片:确认期间背后的按钮不该再被点到
    <div className="anim-fade absolute inset-0 z-20 flex items-end justify-center bg-card/75 p-3 backdrop-blur-[2px] sm:items-center sm:p-6">
      <div
        ref={trapRef}
        onKeyDown={onTrapKeyDown}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={bodyId}
        tabIndex={-1}
        className="anim-fade-up w-full max-w-md rounded-xl border border-destructive/25 bg-card p-4 shadow-[0_18px_40px_-12px_rgb(30_58_46/0.35)] outline-none sm:p-5"
      >
        <div className="flex items-start gap-3">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-destructive/10 text-destructive">
            <TriangleAlert aria-hidden className="size-4" />
          </span>
          <div className="min-w-0">
            <h3 id={titleId} className="text-[15px] font-semibold leading-snug">
              吊销并重装 {machineName}?
            </h3>
            <p className="mt-0.5 break-all font-mono text-[12px] text-muted-foreground">{address}</p>
          </div>
        </div>
        <div id={bodyId} className="mt-3 space-y-2 text-[13px] leading-relaxed text-foreground/85">
          <p>确认后会立即:</p>
          <ul className="space-y-1">
            {REINSTALL_EFFECTS.map((effect) => (
              <li key={effect} className="flex gap-2">
                <span aria-hidden className="mt-2 size-1.5 shrink-0 rounded-full bg-destructive/70" />
                {effect}
              </li>
            ))}
          </ul>
          <p className="text-[12px] text-muted-foreground">旧节点一经吊销无法恢复。</p>
        </div>
        <div className="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <ActionButton ref={safeRef} tone="secondary" onClick={onCancel}>
            先不重装
          </ActionButton>
          <ActionButton tone="danger-solid" loading={busy} onClick={onConfirm}>
            吊销并重装
          </ActionButton>
        </div>
      </div>
    </div>
  )
}
