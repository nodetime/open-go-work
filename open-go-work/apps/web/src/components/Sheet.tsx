/** 通用底部弹层(motion 驱动,2026-12-11 体验升级):
 *  背景淡入 + 内容 spring 上滑,关闭有退场(AnimatePresence)——
 *  终结移动端 sheet「闪现/闪没」的硬切。全站 sheet 统一走这里,
 *  动画曲线单点维护;reduced-motion 由 main.tsx 的 MotionConfig 全局接管。 */
import type { ReactNode } from "react"
import { AnimatePresence, motion } from "motion/react"
import { cn } from "@/lib/utils"

export function Sheet({
  open,
  onClose,
  label,
  children,
  className,
  side = "bottom",
}: {
  open: boolean
  onClose: () => void
  /** 无障碍:dialog 的可读名 */
  label: string
  children: ReactNode
  /** 内容区追加类(各处自己定宽高/内距) */
  className?: string
  /** bottom=底部上拉(全站默认);left=左侧半屏抽屉(千问办公式:
   *  44vw 覆盖 + 主内容露一半 + 右缘大圆角,遮罩放浅保共存感) */
  side?: "bottom" | "left"
}) {
  const left = side === "left"
  return (
    <AnimatePresence>
      {open && (
        <>
          <motion.div
            aria-hidden
            className={cn("fixed inset-0 z-30", left ? "bg-black/35" : "bg-black/40")}
            onClick={onClose}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
          />
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label={label}
            className={cn(
              left
                ? "fixed inset-y-0 left-0 z-40 flex w-[64vw] max-w-80 flex-col rounded-r-2xl border-r border-border bg-card shadow-2xl"
                : "fixed inset-x-0 bottom-0 z-40 rounded-t-xl border-t border-border bg-card shadow-2xl",
              className,
            )}
            initial={left ? { x: "-100%" } : { y: "100%" }}
            animate={left ? { x: 0 } : { y: 0 }}
            exit={left ? { x: "-100%" } : { y: "100%" }}
            transition={{ type: "spring", stiffness: 400, damping: 38 }}
          >
            {children}
          </motion.div>
        </>
      )}
    </AnimatePresence>
  )
}

/** 轻量弹出层入场(motion 包装):scale 0.98 + 下沉 4px 弹入,150ms——
 *  输入卡周围的二级浮层(模型菜单/上下文弹层/资源卡)统一质感。
 *  只管进场(浮层关闭多为条件卸载,退场交给各自交互节奏)。 */
export function Pop({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <motion.div
      className={className}
      initial={{ opacity: 0, y: 4, scale: 0.98 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ duration: 0.15, ease: [0.16, 1, 0.3, 1] }}
    >
      {children}
    </motion.div>
  )
}
