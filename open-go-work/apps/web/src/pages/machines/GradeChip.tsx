/** 评估项等级标签(PASS / WARN / FAIL):详情面板与一键接入结果共用。 */
import type { AssessmentGrade } from "@/lib/machines"
import { cn } from "@/lib/utils"

const GRADE_CLASS: Record<AssessmentGrade, string> = {
  PASS: "text-grow-ink",
  WARN: "text-accent-foreground bg-accent/20",
  FAIL: "text-destructive bg-destructive/10",
}

export function GradeChip({ grade }: { grade: AssessmentGrade }) {
  return (
    <span
      className={cn(
        "inline-flex w-12 shrink-0 justify-center rounded-sm px-1 py-0.5 font-mono text-[10px] font-semibold",
        GRADE_CLASS[grade],
      )}
    >
      {grade}
    </span>
  )
}

