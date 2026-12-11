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
