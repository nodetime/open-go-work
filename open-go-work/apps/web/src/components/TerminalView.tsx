/** 终端视图:项目终端(详情页内全屏覆盖层)与机器终端(独立页面 /terminal/…,新标签页)共用。

 *  显示用 xterm;输入按设备分两种:
 *  - 物理键盘(桌面):xterm 自己的输入口,即敲即发,和以前一样。
 *  - 触屏(手机/平板 H5):终端只负责显示,打字走底部一条真实的输入栏。
 *    直接往 xterm 的隐藏输入口里打字在手机上很脆——键盘一收焦点就丢、输入法的拼音会漏进
 *    shell、打到一半点附加键前面半截就断。输入栏是真 <input>:切走再回来内容还在,
 *    中文由系统输入法处理,回车才发;点附加键(补全/历史/中断)时先把半截命令原样送进终端
 *    再发按键。需要逐键直达(vim 之类)时可切「直输」。
 *
 *  高度跟着可视视口走(visualViewport):软键盘弹出来,终端、输入栏、按键条都还在键盘上方。
 *  断线自动重连(重连重收 replay,画面不断档);bash 退出后自动收起。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { Terminal } from "@xterm/xterm"
import { FitAddon } from "@xterm/addon-fit"
import "@xterm/xterm/css/xterm.css"
import { Minus, Plus, TerminalSquare, X } from "lucide-react"
import { cn } from "@/lib/utils"
import { terminalPath, terminalTitle, type TerminalTarget } from "@/lib/terminalTarget"
import { createTerminalSocket, type TerminalSocket, type TermPhase } from "@/lib/terminalApi"
import { inputAction } from "@/lib/terminalInput"

const PHASE_TEXT: Record<TermPhase, string> = {
  dialing: "连接中…",
  up: "",
  reconnecting: "连接断了,重连中…",
  closed: "终端已结束",
  error: "连接被拒",
}

/** 附加键:一键发常用控制序列(软键盘敲不出 Ctrl/Esc/方向)。点按不抢焦点,键盘不收。 */
const KEY_BAR: { label: string; seq: string; title: string }[] = [
  { label: "Esc", seq: "\x1b", title: "Escape" },
  { label: "Tab", seq: "\t", title: "补全(先把输入栏里的半截送进去)" },
  { label: "Ctrl·C", seq: "\x03", title: "中断前台命令" },
  { label: "Ctrl·L", seq: "\x0c", title: "清屏" },
  { label: "Ctrl·D", seq: "\x04", title: "EOF / 退出" },
  { label: "←", seq: "\x1b[D", title: "光标左移" },
  { label: "→", seq: "\x1b[C", title: "光标右移" },
  { label: "↑", seq: "\x1b[A", title: "上一条历史" },
  { label: "↓", seq: "\x1b[B", title: "下一条历史" },
]

const FONT_KEY = "ogw_term_font_size"
const MIN_FONT = 10
const MAX_FONT = 22
const BG = "#1E2721"

function readFont(touch: boolean): number {
  try {
    const v = Number(localStorage.getItem(FONT_KEY))
    if (v >= MIN_FONT && v <= MAX_FONT) return v
  } catch {
    /* 拿不到存储就用默认 */
  }
  return touch ? 14 : 13
}

/** 触屏设备(手机/平板):主输入是手指,没有可靠的物理键盘。 */
function hasTouchPointer(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(pointer: coarse)").matches
}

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
  // 目标按 WS 路径归一成字符串:对象每次渲染都是新引用,直接进依赖会反复重连。
  // 机器名是异步到达的,不能进 key——否则名字一到终端就重连一次
  const targetKey = terminalPath(target)
  const hostRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const sockRef = useRef<TerminalSocket | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [phase, setPhase] = useState<TermPhase>("dialing")
  const [errDetail, setErrDetail] = useState("")
  const [exitCode, setExitCode] = useState<number | null>(null)
  const [touch] = useState(() => hasTouchPointer())
  const [fontSize, setFontSize] = useState(() => readFont(hasTouchPointer()))
  const [direct, setDirect] = useState(false)
  const [draft, setDraft] = useState("")
  const [notice, setNotice] = useState("")
  const [viewport, setViewport] = useState<{ top: number; left: number; width: number; height: number } | null>(null)

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    const term = new Terminal({
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
      fontSize: readFont(hasTouchPointer()),
      cursorBlink: true,
      scrollback: 4000,
      theme: { background: BG, foreground: "#D8E2DC", cursor: "#A3C9A8" },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(host)
    try {
      fit.fit()
    } catch {
      /* 容器未布局完:尺寸观察器里再 fit */
    }
    termRef.current = term
    fitRef.current = fit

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
    // xterm 自身的输入(物理键盘,或触屏的「直输」模式)→ WS
    term.onData((d) => sock.send(d))
    if (!hasTouchPointer()) term.focus()
    return () => {
      sock.close()
      term.dispose()
      termRef.current = null
      fitRef.current = null
      sockRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 目标由 targetKey 唯一决定
  }, [targetKey])

  // 高度跟着可视视口走:软键盘弹出/收起、横竖屏切换时,终端区随之变化,重新排版并告知对端
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return
    const apply = () =>
      setViewport({ top: vv.offsetTop, left: vv.offsetLeft, width: vv.width, height: vv.height })
    apply()
    vv.addEventListener("resize", apply)
    vv.addEventListener("scroll", apply)
    return () => {
      vv.removeEventListener("resize", apply)
      vv.removeEventListener("scroll", apply)
    }
  }, [])

  useEffect(() => {
    const host = hostRef.current
    if (!host || typeof ResizeObserver === "undefined") return
    let last = ""
    const observer = new ResizeObserver(() => {
      const term = termRef.current
      if (!term) return
      try {
        fitRef.current?.fit()
      } catch {
        /* 未挂载 */
      }
      const size = `${term.rows}x${term.cols}`
      if (size !== last) {
        last = size
        sockRef.current?.resize(term.rows, term.cols)
      }
    })
    observer.observe(host)
    return () => observer.disconnect()
  }, [targetKey])

  // 终端开着时锁住页面滚动:手机上拖动屏幕、键盘弹出都不该把整页带走
  useEffect(() => {
    const root = document.documentElement
    const before = root.style.overflow
    root.style.overflow = "hidden"
    return () => {
      root.style.overflow = before
    }
  }, [])

  useEffect(() => {
    const term = termRef.current
    if (!term) return
    term.options.fontSize = fontSize
    try {
      fitRef.current?.fit()
      sockRef.current?.resize(term.rows, term.cols)
    } catch {
      /* 未挂载 */
    }
    try {
      localStorage.setItem(FONT_KEY, String(fontSize))
    } catch {
      /* 存不下就算了 */
    }
  }, [fontSize, targetKey])

  // bash 退出:停一拍让用户看到 exit 状态,再收起
  useEffect(() => {
    if (exitCode == null) return
    const t = window.setTimeout(onExit, 1200)
    return () => window.clearTimeout(t)
  }, [exitCode, onExit])

  /** 按输入模型把输入栏内容/按键送进终端。 */
  const act = useCallback((action: Parameters<typeof inputAction>[1]) => {
    const result = inputAction(draft, action)
    for (const chunk of result.send) sockRef.current?.send(chunk)
    setDraft(result.draft)
    setNotice("")
  }, [draft])

  const pressKey = (seq: string) => {
    act({ type: "key", seq })
    // 焦点留在输入栏(键盘不收);下面按钮的 pointerdown 已 preventDefault,这里点按不会抢走焦点
    if (!direct) inputRef.current?.focus()
    else termRef.current?.focus()
  }

  const toggleDirect = () => {
    if (!direct) act({ type: "direct" })
    setDirect((v) => !v)
    // 直输:焦点交给 xterm 自己的输入口; iOS/安卓软键盘只认用户手势,点按才唤得出
    window.setTimeout(() => {
      if (!direct) termRef.current?.focus()
      else inputRef.current?.focus()
    }, 0)
  }

  const paste = async () => {
    try {
      const text = await navigator.clipboard.readText()
      setDraft((d) => d + text)
      setNotice("")
      inputRef.current?.focus()
    } catch {
      setNotice("读不到剪贴板:请长按输入栏粘贴")
    }
  }

  const keyButton =
    "shrink-0 rounded-md border border-white/15 bg-white/5 px-3 py-2 font-mono text-xs text-[#D8E2DC] active:bg-white/15"
  // 触屏:按下这些按钮时不抢焦点——键盘不收、输入栏里的半截命令不丢
  const keepFocus = { onPointerDown: (e: { preventDefault: () => void }) => e.preventDefault() }

  return (
    <main
      aria-label={terminalTitle(target, machineName)}
      className="z-50 flex flex-col bg-[#1E2721] overscroll-contain"
      style={{
        position: "fixed",
        top: viewport?.top ?? 0,
        left: viewport?.left ?? 0,
        width: viewport?.width ?? "100vw",
        height: viewport?.height ?? "100dvh",
      }}
    >
      {/* 顶栏:标题 + 连接状态 + 字号 + 关闭 */}
      <div className="flex items-center gap-2 border-b border-white/10 px-3 py-1.5">
        <TerminalSquare className="size-4 shrink-0 text-[#A3C9A8]" />
        <span className="min-w-0 truncate text-xs font-medium text-[#D8E2DC]">
          {terminalTitle(target, machineName)}
        </span>
        {PHASE_TEXT[phase] && (
          <span className="min-w-0 truncate text-[11px] text-amber-300/90">
            {PHASE_TEXT[phase]}
            {errDetail ? `:${errDetail}` : ""}
          </span>
        )}
        {exitCode != null && (
          <span className="text-[11px] text-white/50">已退出(code {exitCode}),即将返回…</span>
        )}
        <span className="ml-auto flex shrink-0 items-center gap-0.5">
          <button
            {...keepFocus}
            onClick={() => setFontSize((n) => Math.max(MIN_FONT, n - 1))}
            className="rounded-md p-1.5 text-white/60 hover:bg-white/10 hover:text-white"
            title="缩小字号"
            aria-label="缩小字号"
          >
            <Minus className="size-4" />
          </button>
          <button
            {...keepFocus}
            onClick={() => setFontSize((n) => Math.min(MAX_FONT, n + 1))}
            className="rounded-md p-1.5 text-white/60 hover:bg-white/10 hover:text-white"
            title="放大字号"
            aria-label="放大字号"
          >
            <Plus className="size-4" />
          </button>
          <button
            onClick={onExit}
            className="rounded-md p-1.5 text-white/60 hover:bg-white/10 hover:text-white"
            title="关闭终端(会话保留,闲置 10 分钟后回收)"
            aria-label="关闭终端"
          >
            <X className="size-4" />
          </button>
        </span>
      </div>

      {/* 终端主体。触屏默认点按唤起输入栏(键盘);直输模式或物理键盘则用 xterm 自己的输入口 */}
      <div
        ref={hostRef}
        className="min-h-0 flex-1 px-1 py-1"
        onFocus={(e) => {
          // xterm 在按下时会聚焦它自己的隐藏输入口。输入栏模式下在这里同步把焦点转回输入栏:
          // 发生在同一次点按的事件栈里,键盘照常唤起——晚一拍转会被它再抢回去(实测)
          const helper = (e.target as HTMLElement).classList?.contains("xterm-helper-textarea")
          if (touch && !direct && helper) inputRef.current?.focus()
        }}
      />

      {touch && (
        <div className="shrink-0 border-t border-white/10 pb-[env(safe-area-inset-bottom)]">
          {direct ? (
            <div className="flex items-center gap-2 px-2 py-1.5">
              <span className="min-w-0 flex-1 text-[11px] text-white/50">
                直输:点终端画面唤起键盘,按键直接送达
              </span>
              <button {...keepFocus} onClick={toggleDirect} className={keyButton}>
                回到输入栏
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-2 px-2 pt-1.5">
              <input
                ref={inputRef}
                type="text"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  // 输入法选词时的回车是确认候选,不是发送
                  if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    act({ type: "enter" })
                  }
                }}
                autoCapitalize="off"
                autoCorrect="off"
                autoComplete="off"
                spellCheck={false}
                enterKeyHint="send"
                inputMode="text"
                aria-label="终端输入栏"
                placeholder="输入命令,回车发送"
                className="h-10 min-w-0 flex-1 rounded-md bg-black/30 px-3 text-base text-[#D8E2DC] outline-none placeholder:text-white/30"
              />
              <button
                {...keepFocus}
                onClick={() => act({ type: "enter" })}
                disabled={!draft}
                className="h-10 shrink-0 rounded-md bg-[#A3C9A8] px-3 text-[13px] font-medium text-[#1E2721] disabled:opacity-40"
              >
                发送
              </button>
            </div>
          )}
          <div className="flex items-center gap-1.5 overflow-x-auto px-2 py-1.5 [scrollbar-width:none]">
            {KEY_BAR.map((k) => (
              <button
                key={k.label}
                {...keepFocus}
                onClick={() => pressKey(k.seq)}
                title={k.title}
                className={keyButton}
              >
                {k.label}
              </button>
            ))}
            <button {...keepFocus} onClick={() => void paste()} className={cn(keyButton, "font-sans")}>
              粘贴
            </button>
            {!direct && (
              <button {...keepFocus} onClick={toggleDirect} className={cn(keyButton, "font-sans")}>
                直输
              </button>
            )}
          </div>
          {notice && <p className="px-3 pb-1 text-[11px] text-amber-300/90">{notice}</p>}
        </div>
      )}
    </main>
  )
}
