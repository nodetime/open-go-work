/** 轮文本附件提取(ADR-009):prompt 注入格式两链统一
 *  「(用户发来附件,请先用 Read 工具查看:路径、路径。…)」——路径以「、」分隔。 */
export interface ExtractedAttach {
  images: string[] // 图片后缀 → 缩略图
  files: string[] // 其余 → 可点击 chip
}

const IMG_RE = /\.(png|jpe?g|gif|webp|bmp)$/i

export function extractAttach(prompt: string): ExtractedAttach {
  const m = prompt.match(/请先用 Read 工具查看:([^\n。]+)/)
  if (!m) return { images: [], files: [] }
  const parts = m[1]
    .split("、")
    .map((s) => s.trim())
    .filter((s) => s.length > 0)
  return {
    images: parts.filter((p) => IMG_RE.test(p)),
    files: parts.filter((p) => !IMG_RE.test(p)),
  }
}
