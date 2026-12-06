/** chartData.ts 用例:环图细片合并、实体配色稳定、分位落桶与同桶去重、格式化。
 *  用例数据取自 2026-12-06 生产实测分布——锁的是「图表不骗人」的规则。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  bucketOf,
  colorFor,
  dedupeMarks,
  donutSlices,
  fmtCompact,
  clampLabelX,
  fmtDur,
  isSoloDonut,
  labelRows,
  markLabel,
  type DedupedMark,
} from "../src/lib/chartData.ts"

const PAL = ["#blue", "#orange", "#green", "#yellow", "#pink"]

// 服务端对数分桶(尾部到 30 分钟),与服务端 _HIST_EDGES 同构
const BUCKETS = [
  { label: "<0.1s", lo_ms: 0, count: 0 },
  { label: "0.1-0.3s", lo_ms: 100, count: 0 },
  { label: "0.3-1s", lo_ms: 300, count: 0 },
  { label: "1-3s", lo_ms: 1000, count: 0 },
  { label: "3-10s", lo_ms: 3000, count: 0 },
  { label: "10-30s", lo_ms: 10_000, count: 0 },
  { label: "30s-1m", lo_ms: 30_000, count: 0 },
  { label: "1-3m", lo_ms: 60_000, count: 0 },
  { label: "3-10m", lo_ms: 180_000, count: 0 },
  { label: "10-30m", lo_ms: 600_000, count: 0 },
  { label: "≥30m", lo_ms: 1_800_000, count: 0 },
]

// ------------------------------------------------------------ 环图切片
test("环图:三大片各自独立成片,占比正确(按模型·生产分布)", () => {
  // 生产实测:glm-5.3 59.3% / flash 20.9% / 5.4 19.8%,另有两片各 0.004%
  const slices = [
    { name: "glm-5.3", value: 1_916_683_712 },
    { name: "glm-5.3-flash", value: 675_808_066 },
    { name: "glm-5.4", value: 639_753_342 },
    { name: "deepseek-flash", value: 135_282 },
    { name: "deepseek-chat", value: 87_204 },
  ]
  const order = slices.map((s) => s.name)
  const out = donutSlices(slices, order, PAL)
  assert.deepEqual(
    out.map((s) => s.name),
    ["glm-5.3", "glm-5.3-flash", "glm-5.4", "其他(2 项)"],
  )
  assert.equal(out[0].pct.toFixed(1), "59.3")
  assert.equal(out[1].pct.toFixed(1), "20.9")
  assert.equal(out[2].pct.toFixed(1), "19.8")
  // 细片合并后「其他」保真实值(不丢量)
  assert.equal(out[3].value, 135_282 + 87_204)
  assert.equal(out[3].merged, true)
  // 占比守恒:各片加起来 = 100%
  assert.equal(out.reduce((a, s) => a + s.value, 0), slices.reduce((a, s) => a + s.value, 0))
})

test("环图:0.004% 的扇区必须被合并——渲染出来是 0 像素,不能挂看不见的色块", () => {
  // 按供应商·生产分布:智谱 99.993% + 两片合计 0.007%
  const slices = [
    { name: "智谱", value: 3_232_245_120 },
    { name: "DeepSeek", value: 135_282 },
    { name: "其他", value: 87_204 },
  ]
  const out = donutSlices(slices, ["智谱", "DeepSeek", "其他"], PAL)
  assert.equal(out.length, 2)
  assert.equal(out[0].name, "智谱")
  assert.ok(out[0].pct > 99.9)
  assert.equal(out[1].merged, true)
  assert.equal(out[1].name, "其他(2 项)")
  // 「其他」用中性灰,不占序列色
  assert.equal(out[1].color, "var(--muted-foreground)")
})

test("环图:只有一大片时不产生「其他」(组件据此退化成大字)", () => {
  const out = donutSlices([{ name: "a", value: 100 }], ["a"], PAL)
  assert.equal(out.length, 1)
  assert.equal(out[0].name, "a")
  assert.equal(out[0].pct, 100)
  assert.equal(out[0].merged, undefined)
})

test("环图:总量为零返回空(组件显示「还没有用量记录」)", () => {
  assert.deepEqual(donutSlices([], ["x"], PAL), [])
  assert.deepEqual(donutSlices([{ name: "a", value: 0 }], ["a"], PAL), [])
})

test("环图:细片只有一项时直呼其名,不叫「其他」", () => {
  const out = donutSlices(
    [{ name: "大", value: 9990 }, { name: "小", value: 10 }],
    ["大", "小"],
    PAL,
  )
  assert.equal(out.length, 2)
  assert.equal(out[1].name, "小") // 合并桶里只有它自己,保留名字信息量大
  assert.equal(out[1].merged, true)
})

test("环图:minPct 可调(阈值 25% 时 20.9%/19.8% 两片都被并走)", () => {
  const out = donutSlices(
    [{ name: "a", value: 60 }, { name: "b", value: 21 }, { name: "c", value: 19 }],
    ["a", "b", "c"],
    PAL,
    25,
  )
  assert.deepEqual(out.map((s) => s.name), ["a", "其他(2 项)"])
})

// ------------------------------------------------------------ 独占判定
test("独占判定:合并后只剩 1 个真实实体 → 退化大字(供应商·生产分布)", () => {
  // 生产实测:智谱 99.993% + DeepSeek 0.004% + 其他 0.003%
  const rows = donutSlices(
    [
      { name: "智谱", value: 3_232_245_120 },
      { name: "DeepSeek", value: 135_282 },
      { name: "其他", value: 87_204 },
    ],
    ["智谱", "DeepSeek", "其他"],
    PAL,
  )
  assert.equal(rows.length, 2) // 两片:智谱 + 「其他(2 项)」
  assert.equal(isSoloDonut(rows), true) // 但真实实体只有智谱 → 不该画环图
})

test("独占判定:合并后有 2 个以上真实实体 → 画环图(按模型·生产分布)", () => {
  const rows = donutSlices(
    [
      { name: "glm-5.3", value: 1_916_683_712 },
      { name: "glm-5.3-flash", value: 675_808_066 },
      { name: "glm-5.4", value: 639_753_342 },
      { name: "deepseek-flash", value: 135_282 },
    ],
    ["glm-5.3", "glm-5.3-flash", "glm-5.4", "deepseek-flash"],
    PAL,
  )
  assert.equal(isSoloDonut(rows), false)
})

test("独占判定:恰好两个真实实体各 50% → 画环图(这是真两片,有信息量)", () => {
  const rows = donutSlices(
    [{ name: "a", value: 50 }, { name: "b", value: 50 }],
    ["a", "b"],
    PAL,
  )
  assert.equal(rows.length, 2)
  assert.equal(isSoloDonut(rows), false)
})

test("独占判定:空切片 → 独占(调用方显示空态;不画空环)", () => {
  assert.equal(isSoloDonut([]), true)
})

test("独占判定:只有一片 100%(无「其他」)→ 独占", () => {
  const rows = donutSlices([{ name: "a", value: 100 }], ["a"], PAL)
  assert.equal(isSoloDonut(rows), true)
})

// ------------------------------------------------------------ 配色稳定
test("配色跟随实体而非排名:筛掉一个后幸存者不换色", () => {
  const order = ["glm-5.3", "glm-5.3-flash", "glm-5.4"]
  assert.equal(colorFor("glm-5.3", order, PAL), "#blue")
  assert.equal(colorFor("glm-5.4", order, PAL), "#green") // 第三个实体=第三个色
  // 过滤后只剩 5.4:还是绿色(不因为「现在排第一」变蓝)
  const filtered = donutSlices(
    [{ name: "glm-5.4", value: 10 }],
    order,
    PAL,
  )
  assert.equal(filtered[0].color, "#green")
})

test("配色:实体数超过色板时取模循环(不生成新色)", () => {
  const order = ["a", "b", "c", "d", "e", "f"]
  assert.equal(colorFor("f", order, PAL), PAL[0]) // 第 6 个绕回首色
})

test("配色:未登记的名字落首色,不崩(历史错名/新供应商场景)", () => {
  assert.equal(colorFor("deepseek-chat", ["glm-5.3"], PAL), "#blue")
})

// ------------------------------------------------------------ 分位落桶
test("分位落桶:左闭右开", () => {
  assert.equal(bucketOf(BUCKETS, 50), 0)
  assert.equal(bucketOf(BUCKETS, 100), 1) // 100ms 是第二桶下界
  assert.equal(bucketOf(BUCKETS, 999), 2) // 999ms 仍在 0.3-1s 桶(右开,1s 才进下一桶)
  assert.equal(bucketOf(BUCKETS, 3000), 4) // 3s 属于 [3s,10s)
  assert.equal(bucketOf(BUCKETS, 1_401_000), 9) // 生产 P99 落「10-30m」
  assert.equal(bucketOf(BUCKETS, 5_400_000), 10) // 90 分钟落末桶
})

test("分位落桶:零/负/NaN/空桶返回 -1(调用方据此不画参考线)", () => {
  assert.equal(bucketOf(BUCKETS, 0), -1)
  assert.equal(bucketOf(BUCKETS, -5), -1)
  assert.equal(bucketOf(BUCKETS, Number.NaN), -1)
  assert.equal(bucketOf([], 100), -1)
})

// ------------------------------------------------------------ 同桶去重
test("参考线:P50/P95/P99 落不同桶时各自独立", () => {
  // 生产 TTFT:P50=15s(10-30s) P95=189s(3-10m) P99=1401s(10-30m)
  const marks = dedupeMarks(
    [{ label: "P50", ms: 15_000 }, { label: "P95", ms: 189_000 }, { label: "P99", ms: 1_401_000 }],
    BUCKETS,
  )
  assert.deepEqual(
    marks.map((m) => [m.label, m.bucket]),
    [["P50", 5], ["P95", 8], ["P99", 9]],
  )
})

test("参考线:三者同桶时合并成一条,标签并列(生产排队时长 99/208 轮 <0.1s)", () => {
  const marks = dedupeMarks(
    [{ label: "P50", ms: 40 }, { label: "P95", ms: 70 }, { label: "P99", ms: 90 }],
    BUCKETS,
  )
  assert.equal(marks.length, 1)
  assert.equal(marks[0].label, "P50·P95·P99")
  assert.equal(marks[0].bucket, 0)
  assert.equal(marks[0].ms, 90) // 取最大
})

test("参考线:同桶合并时 parts 保留各自原值(「P95·P99 28m30s」会让人以为两分位相等)", () => {
  // 生产生成时长:P95=13m57s 与 P99=28m30s 都落「10-30m」桶
  const marks = dedupeMarks(
    [{ label: "P95", ms: 837_000 }, { label: "P99", ms: 1_710_000 }],
    BUCKETS,
  )
  assert.equal(marks.length, 1)
  assert.equal(marks[0].label, "P95·P99")
  assert.equal(marks[0].ms, 1_710_000) // 取最大(参考线落点/排序用)
  // 各自分位值都在,渲染层据此写「P95 13m57s · P99 28m30s」
  assert.deepEqual(marks[0].parts, [
    { label: "P95", ms: 837_000 },
    { label: "P99", ms: 1_710_000 },
  ])
})

test("参考线:单独成条的标记没有 parts(单值标签,不重复写)", () => {
  const marks = dedupeMarks([{ label: "P50", ms: 15_000 }], BUCKETS)
  assert.equal(marks[0].parts, undefined)
})

test("参考线:P95/P99 同桶、P50 独立 → 两条,按桶序排", () => {
  const marks = dedupeMarks(
    [{ label: "P99", ms: 5000 }, { label: "P50", ms: 500 }, { label: "P95", ms: 8000 }],
    BUCKETS,
  )
  assert.deepEqual(
    marks.map((m) => [m.label, m.bucket]),
    [["P50", 2], ["P99·P95", 4]],
  )
})

test("参考线:零值与越界值不画(无样本时 p50=0)", () => {
  assert.deepEqual(
    dedupeMarks([{ label: "P50", ms: 0 }, { label: "P95", ms: 0 }], BUCKETS),
    [],
  )
})

// ------------------------------------------------------------ 格式化
test("fmtDur:各量级格式(纯 ASCII,窄表格列里不会被中文断行点折成两行)", () => {
  assert.equal(fmtDur(40), "40ms")
  assert.equal(fmtDur(1_234), "1.2s") // <10s 留 1 位小数
  assert.equal(fmtDur(14_800), "15s") // ≥10s 取整
  assert.equal(fmtDur(189_000), "3m9s") // 分钟带秒:分位表里 3m9s 与 3m 有区分度
  assert.equal(fmtDur(180_000), "3m") // 整分不带秒
  assert.equal(fmtDur(1_401_000), "23m21s")
  assert.equal(fmtDur(5_400_000), "1.5h")
  assert.equal(fmtDur(-1), "—")
  assert.equal(fmtDur(Number.NaN), "—")
})

test("fmtDur:秒四舍五入进位到 60 时分钟 +1(「2m60s」是错的)", () => {
  // 2m59.6s → 秒 round 成 60 → 应得 3m
  assert.equal(fmtDur(179_600), "3m")
  // 2m59.4s → 秒 round 成 59 → 2m59s
  assert.equal(fmtDur(179_400), "2m59s")
})

test("fmtDur:输出里不含「分」「秒」等 CJK 字符(可断行点)", () => {
  for (const ms of [40, 1_234, 189_000, 1_401_000, 5_400_000]) {
    assert.ok(!/[分秒时]/.test(fmtDur(ms)), `${ms}ms → ${fmtDur(ms)}`)
  }
})

test("fmtCompact:k/m/b 三档(总量在十亿级时 b 用 2 位)", () => {
  assert.equal(fmtCompact(999), "999")
  assert.equal(fmtCompact(135_282), "135.3k")
  assert.equal(fmtCompact(675_808_066), "675.8m")
  assert.equal(fmtCompact(3_232_245_120), "3.23b")
})

// ------------------------------------------------------------ 标签文本与宽度
test("标签文本:单条写「分位 时长」,合并标记写全各自原值", () => {
  // 生产实测 P99 = 1,401,597ms = 23m21.6s → 23m22s
  const single: DedupedMark = { label: "P99", ms: 1_401_597, bucket: 9 }
  assert.equal(markLabel(single).text, "P99 23m22s")
  const merged: DedupedMark = {
    label: "P95·P99", ms: 1_710_000, bucket: 9,
    parts: [{ label: "P95", ms: 837_000 }, { label: "P99", ms: 1_710_000 }],
  }
  assert.equal(markLabel(merged).text, "P95 13m57s · P99 28m30s")
})

test("标签宽度:估计值只许多不可少(以实测字宽为下界)", () => {
  // 实测(recharts 3.10,10px 字号):「P99 23m22s」= 56px;合并标签 24 字符 = 121px
  const single = markLabel({ label: "P99", ms: 1_401_000, bucket: 9 })
  assert.ok(single.width >= 56, `${single.width} < 56`)
  assert.ok(single.width <= 56 * 1.25, `${single.width} 高估过多(白白错行)`)
  const merged = markLabel({
    label: "P95·P99", ms: 1_710_000, bucket: 9,
    parts: [{ label: "P95", ms: 837_000 }, { label: "P99", ms: 1_710_000 }],
  })
  assert.ok(merged.width >= 121 && merged.width <= 121 * 1.25, `${merged.width}`)
})

// ------------------------------------------------------------ 标签错行(按像素)
// 桶像素宽取 2026-12-06 实测:桌面绘图区 434px / 11 桶 = 39.5;手机 280px / 11 = 25.5
const DESKTOP_PX = 39.5
const MOBILE_PX = 25.5
// 实测字宽:P50 xx = 37 / P95 xmxxs = 51 / P99 xxmxxs = 56 / 合并标签 = 121
const W_SHORT = 37, W_MID = 51, W_LONG = 56, W_MERGED = 121

test("错行·桌面首token图:P50 与 P95 同行,P99 挪第 2 行(与实测渲染一致)", () => {
  const marks = [
    { bucket: 5, w: W_SHORT }, // P50 15s → 10-30s
    { bucket: 8, w: W_MID },   // P95 3m10s → 3-10m
    { bucket: 9, w: W_LONG },  // P99 23m22s → 10-30m
  ]
  assert.deepEqual(labelRows(marks, DESKTOP_PX), [0, 0, 1])
  // 依据:P95/P99 中心距 1 桶 = 39.5px < 两个半宽 51.5px → 撞;P50/P95 距 118.5px 不撞
})

test("错行·手机首token图:桶更窄,但三个标签仍只需两行", () => {
  const marks = [{ bucket: 5, w: W_SHORT }, { bucket: 8, w: W_MID }, { bucket: 9, w: W_LONG }]
  assert.deepEqual(labelRows(marks, MOBILE_PX), [0, 0, 1])
})

test("错行·生成时长图:桌面同行不撞,手机上合并标签必须挪行(移动端叠字实锤)", () => {
  // P50 56s → 30s-1m(桶 6);P95 13m57s 与 P99 28m30s 同落 10-30m(桶 9)合并
  const marks = [{ bucket: 6, w: W_SHORT }, { bucket: 9, w: W_MERGED }]
  assert.deepEqual(labelRows(marks, DESKTOP_PX), [0, 0]) // 距 118.5px ≥ 18.5+60.5
  // 手机:距 3 桶 = 76.5px < 79px → 撞。旧实现(固定桶距 3)判「不撞」,两个字叠在一起
  assert.deepEqual(labelRows(marks, MOBILE_PX), [0, 1])
})

test("错行:同一组标签,图越窄行数只增不减(单调性,不会窄图反而更挤)", () => {
  const marks = [
    { bucket: 5, w: W_SHORT }, { bucket: 6, w: W_SHORT }, { bucket: 9, w: W_MERGED },
  ]
  const rowsAt = (px: number) => Math.max(...labelRows(marks, px)) + 1
  const wide = rowsAt(80), desk = rowsAt(DESKTOP_PX), mob = rowsAt(MOBILE_PX)
  assert.ok(wide <= desk && desk <= mob, `${wide} ${desk} ${mob}`)
})

test("错行:标签越宽越容易挪行(合并标签比单条长,更早需要错开)", () => {
  // 中心距 2 桶 = 79px
  assert.deepEqual(labelRows([{ bucket: 0, w: 40 }, { bucket: 2, w: 110 }], DESKTOP_PX), [0, 0]) // 75 ≤ 79
  assert.deepEqual(labelRows([{ bucket: 0, w: 40 }, { bucket: 2, w: 120 }], DESKTOP_PX), [0, 1]) // 80 > 79
})

test("错行:贪心复用低行——隔远的标签回到第 1 行,不无谓增高", () => {
  // 相邻两桶必撞;第 4 桶离桶 0 已 4 桶 → 回第 1 行
  assert.deepEqual(
    labelRows([{ bucket: 0 }, { bucket: 1 }, { bucket: 4 }], DESKTOP_PX),
    [0, 1, 0],
  )
})

test("错行:缺省宽度 76px(未给 w 的标签)", () => {
  // 桌面:相邻桶(39.5px < 76)必撞;隔一个桶(2 桶 = 79px ≥ 76)不撞,回第 1 行
  assert.deepEqual(labelRows([{ bucket: 0 }, { bucket: 1 }, { bucket: 2 }], DESKTOP_PX), [0, 1, 0])
  assert.deepEqual(labelRows([{ bucket: 0 }, { bucket: 1 }, { bucket: 3 }], DESKTOP_PX), [0, 1, 0])
  // 手机上三个相邻桶:两两都撞 → 各占一行
  assert.deepEqual(labelRows([{ bucket: 0 }, { bucket: 1 }, { bucket: 2 }], MOBILE_PX), [0, 1, 2])
  // 手机上桶 0 与桶 3 距 3×25.5 = 76.5px ≥ 76 → 恰好不撞,回第 1 行
  assert.deepEqual(labelRows([{ bucket: 0 }, { bucket: 1 }, { bucket: 3 }], MOBILE_PX), [0, 1, 0])
})

test("错行:空输入返回空;同桶两条(防御)分到不同行;桶宽为 0 不除零不崩", () => {
  assert.deepEqual(labelRows([], DESKTOP_PX), [])
  assert.deepEqual(labelRows([{ bucket: 4 }, { bucket: 4 }], DESKTOP_PX), [0, 1])
  assert.deepEqual(labelRows([{ bucket: 0 }, { bucket: 1 }], 0), [0, 1])
})

// ------------------------------------------------------------ 标签边缘钳制
test("标签钳制:图内的标签不动;贴边的挪回图内(末桶标签被裁实锤)", () => {
  // 手机实测:绘图区 36..316,末桶中心 x=303
  assert.equal(clampLabelX(176, 18.5, 36, 316), 176) // 图中:原样
  // 末桶「P99 28m30s」(半宽 28):303+28 = 331 > 316 → 伸出图外 → 钳到 316-28 = 288
  assert.equal(clampLabelX(303, 28, 36, 316), 288)
  // 首桶中心 x=49,半宽 60:49-60 = -11 < 36 → 钳到 36+60 = 96
  assert.equal(clampLabelX(49, 60, 36, 316), 96)
})

test("标签钳制:标签比绘图区还宽时居中(两侧均匀溢出,不偏向一边)", () => {
  assert.equal(clampLabelX(300, 200, 36, 316), 176)
})
