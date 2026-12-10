/** 评估项等级标签(PASS / WARN / FAIL):详情面板与一键接入结果共用。
 *  三档都给底色:只靠字色区分时,PASS 在白底上像一段普通文字,扫视时对不齐。 */
import type { AssessmentGrade } from "@/lib/machines"
import { cn } from "@/lib/utils"

const GRADE_CLASS: Record<AssessmentGrade, string> = {
  PASS: "bg-primary/15 text-grow-ink",
  WARN: "bg-accent/20 text-accent-foreground",
  FAIL: "bg-destructive/10 text-destructive",
}

/** 读屏念「PASS」意义不明,补一个中文说法 */
const GRADE_SPOKEN: Record<AssessmentGrade, string> = {
  PASS: "通过",
  WARN: "需留意",
  FAIL: "不通过",
}

export interface GradeChipProps {
  grade: AssessmentGrade
}

export function GradeChip({ grade }: GradeChipProps) {
  return (
    <span
      className={cn(
        "inline-flex h-5 w-11 shrink-0 items-center justify-center rounded-full font-mono text-[10px] font-semibold tracking-wide",
        GRADE_CLASS[grade],
      )}
    >
      <span aria-hidden>{grade}</span>
      <span className="sr-only">{GRADE_SPOKEN[grade]}</span>
    </span>
  )
}
