/** 站点(ADR-013)纯元数据:类型、端口段、URL 拼装、状态灯。
 *  零 import——node --test 可直接测(tests/sitesMeta.test.ts),
 *  fetch 封装在 ./sitesApi(带鉴权,进不了 node 测试链)。 */

/** §0 契约常量的前端镜像(SITE_PORT_MIN/MAX,端口段 4700-4799)。 */
export const SITE_PORT_MIN = 4700
export const SITE_PORT_MAX = 4799

/** 项目站点条目(GET /api/projects/{pid}/sites 的元素,Task A4 契约)。 */
export interface SiteItem {
  id: number
  project_id: number
  name: string
  dir: string
  cmd: string
  port: number | null
  status: string // registered / running / paused / failed / dead
  created_at: string | null
  updated_at: string | null
  last_probe_at: string | null
  probe_ok: boolean | null
}

/** 全局端口登记条目(GET /api/port-registry,ADR-013 §3.1 平台表)。 */
export interface PortRegistryItem {
  port: number
  project_id: number
  project_name?: string | null // A4 若不回退项目名,UI 显示 #id
  site_name: string
  bind_ip: string
  status: string
  registered_at: string | null
  last_probe_at: string | null
  probe_ok: boolean | null
}

/** 发布表单输入(POST /api/projects/{pid}/sites)。 */
export interface SiteCreateIn {
  name: string
  dir: string
  cmd: string
  port?: number | null
}

/** 表单端口串 → 段内端口;段外/非数字一律 null(8080 这类是命令参数)。 */
export function parseSitePort(raw: string): number | null {
  const s = raw.trim()
  if (!/^\d+$/.test(s)) return null
  const p = Number(s)
  return p >= SITE_PORT_MIN && p <= SITE_PORT_MAX ? p : null
}

/** 站点访问 URL:hostname 取管理台地址(同一台部署机);空回环兜底。 */
export function siteUrl(port: number | null, hostname: string): string | null {
  if (!port) return null
  return `http://${hostname || "127.0.0.1"}:${port}`
}

const STATUS_META: Record<string, { label: string; dot: string }> = {
  running: { label: "运行中", dot: "bg-primary" },
  paused: { label: "已暂停", dot: "bg-amber-500" },
  registered: { label: "已登记", dot: "bg-border" },
  failed: { label: "启动失败", dot: "bg-destructive" },
  dead: { label: "已挂", dot: "bg-destructive animate-pulse" },
}

/** 状态灯:未知状态原样透显 + 灰灯(后端新增状态不炸 UI)。 */
export function siteStatusMeta(status: string): { label: string; dot: string } {
  return STATUS_META[status] ?? { label: status, dot: "bg-border" }
}
