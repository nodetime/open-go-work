/** ADR-015 项目终端视图:项目详情内全屏覆盖层。

 *  xterm.js ⇄ /ws/terminal/{projectId} 或 /ws/machine-terminal/{machineId}(见 lib/terminalApi);
 *  断线自动重连(重连重收 replay,画面不断档),bash exit 后 1s 自动回;
 *  移动端底部常用键条(Esc/Tab/Ctrl 组合/方向),可收起。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { Terminal } from "@xterm/xterm"
import { FitAddon } from "@xterm/addon-fit"
import "@xterm/xterm/css/xterm.css"
import { ChevronDown, ChevronUp, TerminalSquare, X } from "lucide-react"
import { cn } from "@/lib/utils"
import { terminalPath, terminalTitle, type TerminalTarget } from "@/lib/terminalTarget"
import { createTerminalSocket, type TerminalSocket, type TermPhase } from "@/lib/terminalApi"

const PHASE_TEXT: Record<TermPhase, string> = {
  dialing: "连接中…",
  up: "",
  reconnecting: "连接断了,重连中…",
  closed: "终端已结束",
  error: "连接被拒",
}

/** 移动端键条:一键发常用控制序列(软键盘敲不出 Ctrl/Esc)。 */
const KEY_BAR: { label: string; seq: string; title: string }[] = [
  { label: "Esc", seq: "\x1b", title: "Escape" },
  { label: "Tab", seq: "\t", title: "Tab 补全" },
  { label: "Ctrl·C", seq: "\x03", title: "中断前台命令" },
  { label: "Ctrl·D", seq: "\x04", title: "EOF / 退出" },
  { label: "Ctrl·L", seq: "\x0c", title: "清屏" },
  { label: "↑", seq: "\x1b[A", title: "上一条历史" },
  { label: "↓", seq: "\x1b[B", title: "下一条历史" },
]

export function TerminalView({
  target,
  machineName,
  onExit,
}: {
  target: TerminalTarget
  /** 机器级终端标题用;项目终端忽略 */
  machineName?: string
  onExit: () => void
}) {
  // 目标按路径归一成字符串:对象每次渲染都是新引用,直接进依赖会反复重连
  const targetKey = terminalPath(target)
  const hostRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const sockRef = useRef<TerminalSocket | null>(null)
  const [phase, setPhase] = useState<TermPhase>("dialing")
  const [errDetail, setErrDetail] = useState("")
  const [keyBarOpen, setKeyBarOpen] = useState(true)
  const [exitCode, setExitCode] = useState<number | null>(null)

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    const term = new Terminal({
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
      fontSize: 13,
      cursorBlink: true,
      scrollback: 4000,
      theme: {
        background: "#1E2721",
        foreground: "#D8E2DC",
        cursor: "#A3C9A8",
      },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(host)
    try {
      fit.fit()
    } catch {
      /* 容器未布局完:resize 回调里再 fit */
    }
    termRef.current = term

    const sock = createTerminalSocket({
      target,
      rows: term.rows, // fit 同步可得,auth 即带真实尺寸
      cols: term.cols,
      onOutput: (data, kind) => {
        // 重连的 replay 是全量重放:先清屏再写,否则历史重复刷一遍(评审 S4)
        if (kind === "replay") term.reset()
        term.write(data)
      },
      onExit: (code) => setExitCode(code),
      onPhase: (p, detail) => {
        setPhase(p)
        setErrDetail(detail ?? "")
      },
    })
    sockRef.current = sock
    // xterm 输入 → WS;窗口变化即 resize(vim/htop 跟随)
    term.onData((d) => sock.send(d))
    const onWinResize = () => {
      try {
        fit.fit()
      } catch {
        /* 未挂载 */
      }
      sock.resize(term.rows, term.cols)
    }
    window.addEventListener("resize", onWinResize)
    term.focus()
    return () => {
      window.removeEventListener("resize", onWinResize)
      sock.close()
      term.dispose()
      termRef.current = null
      sockRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- target 由 targetKey 唯一决定
  }, [targetKey])

  // bash 退出:停一拍让用户看到 exit 状态,再自动回项目页
  useEffect(() => {
    if (exitCode == null) return
    const t = window.setTimeout(onExit, 1200)
    return () => window.clearTimeout(t)
  }, [exitCode, onExit])

  const sendKey = useCallback((seq: string) => {
    termRef.current?.focus()
    sockRef.current?.send(seq)
  }, [])

  return (
    <div className="anim-fade-up fixed inset-0 z-50 flex flex-col bg-[#1E2721]">
      {/* 顶栏:项目终端 + 连接状态 + 关闭 */}
      <div className="flex items-center gap-2 border-b border-white/10 px-3 py-2">
        <TerminalSquare className="size-4 text-[#A3C9A8]" />
        <span className="text-xs font-medium text-[#D8E2DC]">{terminalTitle(target, machineName)}</span>
        {PHASE_TEXT[phase] && (
          <span className="text-[11px] text-amber-300/90">
            {PHASE_TEXT[phase]}
            {errDetail ? `:${errDetail}` : ""}
          </span>
        )}
        {exitCode != null && (
          <span className="text-[11px] text-white/50">已退出(code {exitCode}),即将返回…</span>
        )}
        <button
          onClick={onExit}
          className="ml-auto rounded-md p-1.5 text-white/60 hover:bg-white/10 hover:text-white"
          title="关闭终端视图(会话保留,闲置 10 分钟后回收)"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* 终端主体:点按即聚焦——iOS/安卓软键盘只认用户手势,
          useEffect 里的 focus() 弹不出键盘,必须点按唤起 */}
      <div
        ref={hostRef}
        className="min-h-0 flex-1 px-1 py-1"
        onPointerDown={() => termRef.current?.focus()}
      />

      {/* 移动端键条:窄屏显示,可收起 */}
      <div className="border-t border-white/10 md:hidden">
        <button
          onClick={() => setKeyBarOpen((v) => !v)}
          className="flex w-full items-center justify-center gap-1 py-1 text-[11px] text-white/50 active:bg-white/5"
        >
          {keyBarOpen ? <ChevronDown className="size-3.5" /> : <ChevronUp className="size-3.5" />}
          {keyBarOpen ? "收起键条" : "展开键条"}
        </button>
        {keyBarOpen && (
          <div className="flex flex-wrap gap-1.5 px-2 pb-2">
            {KEY_BAR.map((k) => (
              <button
                key={k.label}
                onClick={() => sendKey(k.seq)}
                title={k.title}
                className={cn(
                  "min-w-11 rounded-md border border-white/15 bg-white/5 px-2.5 py-2",
                  "font-mono text-xs text-[#D8E2DC] active:bg-white/15",
                )}
              >
                {k.label}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
