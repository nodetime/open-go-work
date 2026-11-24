/** 友好时间(Codex 桌面端风格):今天 HH:mm / 昨天 / 周X(7天内)/ 月日 / 往年带年。 */

const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"] as const

const hm = (d: Date) =>
  `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`

/** 日历日序号:按本地年月日折算,免时刻差/DST 把昨天深夜误判成今天。 */
const calDay = (d: Date) =>
  Math.floor(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86_400_000)

export function formatFriendlyTime(iso: string, now: Date = new Date()): string {
  const t = new Date(iso)
  if (Number.isNaN(t.getTime())) return ""
  const diffDays = calDay(now) - calDay(t)
  // 未来(时钟偏差)与今天同档兜底,只显示时刻
  if (diffDays <= 0) return hm(t)
  if (diffDays === 1) return `昨天 ${hm(t)}`
  if (diffDays < 7) return `${WEEKDAYS[t.getDay()]} ${hm(t)}`
  if (t.getFullYear() === now.getFullYear()) return `${t.getMonth() + 1}月${t.getDate()}日 ${hm(t)}`
  return `${t.getFullYear()}年${t.getMonth() + 1}月${t.getDate()}日 ${hm(t)}`
}
