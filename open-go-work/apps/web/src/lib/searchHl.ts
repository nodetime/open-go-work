/** 搜索命中高亮切分(2026-12-06 文件搜索):纯函数,零 React/零依赖,
 *  shared.tsx 的搜索结果行用 <mark> 渲染命中段前先在这里切段。
 *  规则与后端一致:不区分大小写的子串匹配;q 空时整段不命中。 */
export interface HlSeg {
  t: string
  hit: boolean
}

export function hlSegments(text: string, q: string): HlSeg[] {
  const needle = q.trim()
  if (!needle) return [{ t: text, hit: false }]
  const out: HlSeg[] = []
  const lowText = text.toLowerCase()
  const lowQ = needle.toLowerCase()
  let i = 0
  while (i < text.length) {
    const at = lowText.indexOf(lowQ, i)
    if (at < 0) {
      out.push({ t: text.slice(i), hit: false })
      break
    }
    if (at > i) out.push({ t: text.slice(i, at), hit: false })
    out.push({ t: text.slice(at, at + needle.length), hit: true })
    i = at + needle.length
  }
  return out
}
