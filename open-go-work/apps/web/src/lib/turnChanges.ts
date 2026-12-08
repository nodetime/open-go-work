/** 每轮更改(参照 Orca,纯函数):回答下方「N 个已更改的文件 +A -R」的合计、折叠切分与 diff 行号。
 *  只允许 import type:node --test 剥掉类型即可直接运行。 */
import type { ChangedFile, DiffHunk } from "./sessionsApi"

/** 默认显示的文件数,多出的折叠成「再显示 N 个文件」(与 Orca 一致) */
export const VISIBLE_FILES = 20

export interface ChangeTotals {
  added: number
  removed: number
  /** 任一文件不精确(补丁封顶、历史估算)即为真 */
  partial: boolean
}

export function changeTotals(files: readonly ChangedFile[]): ChangeTotals {
  return files.reduce<ChangeTotals>(
    (sum, f) => ({
      added: sum.added + (f.added ?? 0),
      removed: sum.removed + (f.removed ?? 0),
      partial: sum.partial || f.partial === true,
    }),
    { added: 0, removed: 0, partial: false },
  )
}

export function splitVisible<T>(
  items: readonly T[],
  expanded: boolean,
  limit = VISIBLE_FILES,
): { visible: T[]; hidden: number } {
  if (expanded || items.length <= limit) return { visible: [...items], hidden: 0 }
  return { visible: items.slice(0, limit), hidden: items.length - limit }
}

export interface DiffRow {
  /** 行在 diff 里的坐标(分块序号:行序号),做渲染 key:同一份 diff 不会重排 */
  key: string
  kind: "add" | "del" | "ctx" | "gap"
  text: string
  oldNo: number | null
  newNo: number | null
}

/** 分块 -> 显示行。起始行号 0 = 未知(历史调用按入参生成的分块),行号给 null;
 *  分块之间插 gap;"\" 开头的行(No newline at end of file)不显示。 */
export function diffRows(hunks: readonly DiffHunk[]): DiffRow[] {
  const rows: DiffRow[] = []
  hunks.forEach((hunk, index) => {
    if (index > 0) rows.push({ key: `gap:${index}`, kind: "gap", text: "", oldNo: null, newNo: null })
    let oldNo: number | null = hunk.old_start > 0 ? hunk.old_start : null
    let newNo: number | null = hunk.new_start > 0 ? hunk.new_start : null
    hunk.lines.forEach((line, lineIndex) => {
      const key = `${index}:${lineIndex}`
      const mark = line.charAt(0)
      if (mark === "\\") return
      if (mark === "+") {
        rows.push({ key, kind: "add", text: line.slice(1), oldNo: null, newNo })
        if (newNo !== null) newNo += 1
      } else if (mark === "-") {
        rows.push({ key, kind: "del", text: line.slice(1), oldNo, newNo: null })
        if (oldNo !== null) oldNo += 1
      } else {
        rows.push({ key, kind: "ctx", text: mark === " " ? line.slice(1) : line, oldNo, newNo })
        if (oldNo !== null) oldNo += 1
        if (newNo !== null) newNo += 1
      }
    })
  })
  return rows
}
