/** 终端目标:项目终端(cwd=项目根)或机器级终端(不绑项目,cwd=机器第一个工作目录)。
 *  纯函数独立成文件,便于 node 直接单测(terminalApi 依赖 DOM 与路径别名)。 */
export type TerminalTarget =
  | { kind: "project"; id: number }
  | { kind: "machine"; id: string }

export function terminalPath(target: TerminalTarget): string {
  return target.kind === "project"
    ? `/ws/terminal/${target.id}`
    : `/ws/machine-terminal/${encodeURIComponent(target.id)}`
}

export function terminalTitle(target: TerminalTarget, machineName?: string): string {
  if (target.kind === "project") return `项目 #${target.id} 终端`
  return machineName ? `${machineName} 终端` : `机器 #${target.id} 终端`
}

/** 终端独立成页的路由:/terminal/machine/<id>、/terminal/project/<id>(新标签页打开,不占当前页)。 */
export function terminalUrl(target: TerminalTarget): string {
  return target.kind === "project"
    ? `/terminal/project/${target.id}`
    : `/terminal/machine/${encodeURIComponent(target.id)}`
}

export function terminalTargetFromPath(pathname: string): TerminalTarget | null {
  const m = /^\/terminal\/(machine|project)\/([^/]+)$/.exec(pathname)
  if (!m) return null
  let id: string
  try {
    id = decodeURIComponent(m[2])
  } catch {
    return null
  }
  if (m[1] === "project") return /^\d+$/.test(id) ? { kind: "project", id: Number(id) } : null
  return id ? { kind: "machine", id } : null
}

/** 终端页关不掉(不是脚本/链接打开的标签页)时的退路。 */
export function terminalOrigin(target: TerminalTarget): string {
  return target.kind === "machine" ? "/machines" : "/projects"
}
