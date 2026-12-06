/** 图表数据塑形(2026-12-06 用量页丰富化):纯函数,零 React/零依赖,
 *  供 components/charts.tsx 的 Donut/SegBar/HistChart 画之前调用。
 *  纪律:合并/配色/分位落桶这些「会骗人的判断」全在这里,可被单测锁住;
 *  组件只负责渲染。 */

/** 实体 → 色槽的稳定分配:同一个名字在任何图里永远是同一个颜色。
 *  规范「颜色跟随实体而非排名」:筛掉某个模型后,幸存者不许换色。
 *  做法是把名字按首次出现序登记进调色板序表(调用方传入已排序的全量名单)。 */
export function colorFor(name: string, order: readonly string[], palette: readonly string[]): string {
  const i = order.indexOf(name)
  return palette[(i < 0 ? 0 : i) % palette.length]
}

export interface SliceIn {
  name: string
  value: number
}

export interface SliceOut extends SliceIn {
  /** 占比(0-100) */
  pct: number
  color: string
  /** 是否被合并进「其他」(原图例tooltip 用) */
  merged?: boolean
}

/** 环图切片塑形:占比 < minPct 的细片折进「其他」。
 *
 * 为什么必须合并(2026-12-06 生产实测):按供应商是 智谱 99.993% /
 * DeepSeek 0.004% / 其他 0.003%——0.004% 的扇区在 200px 环上是 0 像素,
 * 图例里却挂着一个永远看不见的色块。合并后「其他」至少诚实地表示
 * 「这里还有东西,但小到画不出来」。
 *
 * 「其他」固定用中性灰(不用序列色):序列色代表一个具体实体,「其他」不是。
 */
export function donutSlices(
  slices: readonly SliceIn[],
  order: readonly string[],
  palette: readonly string[],
  minPct = 1,
): SliceOut[] {
  const total = slices.reduce((a, s) => a + s.value, 0)
  if (total <= 0) return []
  const sorted = [...slices].sort((a, b) => b.value - a.value)
  const big: SliceIn[] = []
  const rest: SliceIn[] = []
  for (const s of sorted) {
    if ((s.value / total) * 100 >= minPct) big.push(s)
    else rest.push(s)
  }
  const out: SliceOut[] = big.map((s) => ({
    ...s,
    pct: (s.value / total) * 100,
    color: colorFor(s.name, order, palette),
  }))
  if (rest.length > 0) {
    const restValue = rest.reduce((a, s) => a + s.value, 0)
    out.push({
      // 只有一项时不改名:直呼其名比「其他」信息量大
      name: rest.length === 1 ? rest[0].name : `其他(${rest.length} 项)`,
      value: restValue,
      pct: (restValue / total) * 100,
      color: "var(--muted-foreground)",
      merged: true,
    })
  }
  return out
}

/** 环图该不该退化成「独占大字」:合并后真实实体 ≤ 1 个就该。
 *
 * 判断看合并后、不是合并前——2026-12-06 预览截图实锤:供应商分布是
 * 智谱 100.0% + 两片各 0.004%,合并后「智谱 + 其他」两片,环图画出来是
 * 几乎一整圈的实心绿圆,信息量比一行大字还少。
 * (规范「两片饼图用统计卡」的精确化:有没有「其他」片不算数,看真实实体。) */
export function isSoloDonut(rows: readonly SliceOut[]): boolean {
  return rows.filter((r) => !r.merged).length <= 1
}

/** 时长 → 人话(直方图参考线标签)。
 *  秒级保留 1 位小数直到 10s(区分 1.2s/1.4s 有意义),之后取整;
 *  分钟取整、小时 1 位。 */
export function fmtDur(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "—"
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)}s`
  if (ms < 3_600_000) {
    const m = Math.floor(ms / 60_000)
    const s = Math.round((ms % 60_000) / 1000)
    // 秒为 0 就只写分(「3m」);进位到 60s 时分钟 +1(「2m60s」是错的)
    return s === 0 ? `${m}m` : s === 60 ? `${m + 1}m` : `${m}m${s}s`
  }
  return `${(ms / 3_600_000).toFixed(1)}h`
}

export interface BucketIn {
  label: string
  lo_ms: number
  count: number
}

/** 分位值落在哪一桶(左闭右开;越界返回 -1)。
 *  对数桶轴上画不出精确 x 坐标,参考线只能标在「所在桶」——这是直方图
 *  固有的精度损失,tooltip/图例里给精确值补偿。 */
export function bucketOf(buckets: readonly BucketIn[], ms: number): number {
  if (!(ms > 0)) return -1
  for (let i = 0; i < buckets.length; i++) {
    const hi = i + 1 < buckets.length ? buckets[i + 1].lo_ms : Number.POSITIVE_INFINITY
    if (ms >= buckets[i].lo_ms && ms < hi) return i
  }
  return -1
}

/** 三个分位参考线去重:P50/P95/P99 落同一桶时只留最高位(标签不叠)。
 *  典型场景:排队时长 99 轮 <0.1s,P50/P95/P95 全在第一桶——三条线三个
 *  标签摞在同一根柱子上不可读。保留 P99(信息量最大),但标明「P50/P95/P99」。 */
export interface DedupedMark {
  label: string
  ms: number
  bucket: number
  /** 同桶合并时:各分位的原值(渲染成分开的标签);单条时为 undefined */
  parts?: { label: string; ms: number }[]
}

export function dedupeMarks(
  marks: readonly { label: string; ms: number | null | undefined }[],
  buckets: readonly BucketIn[],
): DedupedMark[] {
  // null/undefined/非正数 = 无有效样本(服务端「没有」≠「零」语义)→ 不画线
  const placed = marks
    .filter((m): m is { label: string; ms: number } => typeof m.ms === "number" && m.ms > 0)
    .map((m) => ({ ...m, bucket: bucketOf(buckets, m.ms) }))
    .filter((m) => m.bucket >= 0)
  const byBucket = new Map<number, { label: string; ms: number; bucket: number }[]>()
  const out: DedupedMark[] = []
  for (const m of placed) {
    const arr = byBucket.get(m.bucket) ?? []
    arr.push(m)
    byBucket.set(m.bucket, arr)
  }
  for (const [bucket, arr] of byBucket) {
    if (arr.length === 1) {
      out.push(arr[0])
    } else {
      // 同桶多条:保持传入序;值都带上(「P95·P99 28m30s」读者会以为两个分位
      // 相等——其实只是落同一档,P95 更小)。ms 取最大,供排序与参考线落点。
      out.push({
        label: arr.map((a) => a.label).join("·"),
        ms: Math.max(...arr.map((a) => a.ms)),
        bucket,
        // 每条各自的值,渲染成「P95 8m39s · P99 28m30s」
        parts: arr.map((a) => ({ label: a.label, ms: a.ms })),
      })
    }
  }
  return out.sort((a, b) => a.bucket - b.bucket)
}

/** 缩写:1.2k / 3.4m / 2.31b(十亿用 2 位——总量级在十亿时第 2 位才有区分度)。 */
export function fmtCompact(n: number): string {
  if (!Number.isFinite(n)) return "—"
  const abs = Math.abs(n)
  if (abs < 1000) return `${n}`
  if (abs < 1_000_000) return `${(n / 1000).toFixed(1)}k`
  if (abs < 1_000_000_000) return `${(n / 1_000_000).toFixed(1)}m`
  return `${(n / 1_000_000_000).toFixed(2)}b`
}

/** 参考线标签文本与近似宽度(px,10px 字号)。合并标记写全各分位值。 */
export function markLabel(m: DedupedMark): { text: string; width: number } {
  const text = m.parts
    ? m.parts.map((pt) => `${pt.label} ${fmtDur(pt.ms)}`).join(" · ")
    : `${m.label} ${fmtDur(m.ms)}`
  // 10px 字号实测(recharts 3.10,2026-12-06):「P99 23m22s」10 字符 = 56px、
  // 「P95 13m57s · P99 28m30s」24 字符 = 121px,均宽约 5.0px。按 5.6 估再留 4px
  // (高估 10-14%):宁可多错一行,不可叠字——但也不能高估太多,短标签会白白错行。
  return { text, width: Math.round(text.length * 5.6 + 4) }
}

/** 参考线标签的错行分配(直方图顶部):横向会撞的标签分到不同行。
 *
 * 碰撞按像素算,不按桶数(2026-12-06 移动端截图实锤):同一份数据桌面
 * 每桶约 39px、手机约 26px——按固定桶距判断在桌面够用,在手机上
 * 「P50 56s」和「P95 13m57s · P99 28m30s」横向叠成一团。桶越窄、标签
 * 越长(合并标记),需要隔开的距离越大,所以每个标签带自己的宽度 w。
 *
 * 算法:贪心。标签 = 宽 w 的盒子、中心在桶中心;与某行已放的最后一个
 * 标签「中心距 < 两个半宽之和」即撞 → 试下一行,全撞则开新行。
 * 返回与 marks 等长的 row 数组(0 = 最靠下,数字越大越靠上)。
 * marks 须已按 bucket 升序(dedupeMarks 的输出保证)。 */
export function labelRows(
  marks: readonly { bucket: number; w?: number }[],
  /** 一个桶在图上的像素宽 */
  bucketPx: number,
  /** 标签宽度缺省值(px) */
  defaultW = 76,
): number[] {
  const px = Math.max(bucketPx, 1)
  const rows: number[] = []
  // 每一行「最靠右的标签」:中心桶 + 半宽
  const rowEnd: { bucket: number; halfW: number }[] = []
  for (const m of marks) {
    const halfW = (m.w ?? defaultW) / 2
    let row = 0
    while (
      row < rowEnd.length &&
      (m.bucket - rowEnd[row].bucket) * px < rowEnd[row].halfW + halfW
    ) {
      row++
    }
    rows.push(row)
    rowEnd[row] = { bucket: m.bucket, halfW }
  }
  return rows
}

/** 标签中心 x 的边缘钳制:标签整体留在绘图区横向范围内。
 *  首尾桶的标签以桶中心居中时会伸出图外被裁(2026-12-06 移动端实锤:
 *  末桶的「P99 28m30s」被裁成「P99 28m3()」)。返回钳制后的中心 x。 */
export function clampLabelX(
  cx: number,
  halfW: number,
  left: number,
  right: number,
): number {
  if (right - left < halfW * 2) return (left + right) / 2 // 标签比图还宽:居中,两侧均匀溢出
  return Math.min(Math.max(cx, left + halfW), right - halfW)
}

