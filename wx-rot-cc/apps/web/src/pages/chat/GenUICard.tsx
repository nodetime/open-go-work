/**
 * GenUI 卡片(ADR-011):CC 写 genui/*.html → 消息流出「生成 UI」卡片,
 * 点击沙箱预览(iframe srcdoc 注入 window.wxrot 桥),桥的追问回流到当前会话。
 * 桥协议与 packs/genui/references/api.md 对应;项目未挂 genui 包时 steps 里
 * 通常没有 genui/ 产物,天然不激活。
 */
import { useEffect, useState } from "react"
import { Monitor, X } from "lucide-react"
import { cn } from "@/lib/utils"
import { fetchFile } from "@/lib/filesApi"
import type { TurnStep } from "@/lib/sessionsApi"

/** 从轮次步骤里提取 genui 产物:Write 工具、genui/ 目录下的 .html。 */
export function genuiFiles(steps: TurnStep[] | undefined): string[] {
  if (!steps) return []
  const out: string[] = []
  for (const st of steps) {
    if (st.kind !== "tool_use" || !/write/i.test(st.tool || "")) continue
    const m = (st.text + " " + st.payload).match(/[^\s"'`]*genui\/[\w.-]+\.html/gi)
    // 步骤里回显的是绝对路径(headless Write 的 file_path),收敛到
    // 工作区相对的 genui/…,否则 fetchFile 拼进 cwd 必 404
    if (m) out.push(...m.map((x) => x.slice(x.search(/genui\//i))))
  }
  return [...new Set(out)]
}

/** 桥脚本:全部动作 postMessage 给宿主;初始状态由宿主构建时内联(沙箱无 localStorage)。 */
function bridgeScript(initialState: unknown): string {
  return `<script>(function(){
  var init = ${JSON.stringify(initialState ?? null)};
  function post(type, data){ try{ parent.postMessage({ __wxrot: type, data: data }, "*"); }catch(e){} }
  window.wxrot = {
    getWidgetState: function(){ return Promise.resolve(init); },
    setWidgetState: function(s){ post("state", s); return Promise.resolve(); },
    sendFollowUpMessage: function(m){ post("followup", m || {}); return Promise.resolve(); },
    onGlobals: function(cb){ window.__wxrotGlobalsCb = cb; },
    offGlobals: function(){ window.__wxrotGlobalsCb = null; },
  };
  window.addEventListener("message", function(e){
    var d = e.data || {};
    if (d.__wxrotHost === "globals" && window.__wxrotGlobalsCb) window.__wxrotGlobalsCb(d.data);
  });
})();</script>`
}

export function GenUICards({ projectId, files, onFollowUp }: {
  projectId: number | undefined
  files: string[]
  onFollowUp: (prompt: string) => void
}) {
  const [open, setOpen] = useState<string | null>(null)
  if (files.length === 0 || projectId == null) return null
  return (
    <>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {files.map((f) => (
          <button
            key={f}
            onClick={() => setOpen(f)}
            className="inline-flex items-center gap-1.5 rounded-md border border-primary/30 bg-primary/5 px-2.5 py-1 text-[11px] text-primary transition-colors hover:bg-primary/10"
            title="安全沙箱内预览(可交互)"
          >
            <Monitor className="size-3" strokeWidth={1.75} /> 生成 UI {f.split("/").pop()}
          </button>
        ))}
      </div>
      {open && (
        <GenUIPreview
          projectId={projectId}
          path={open}
          onClose={() => setOpen(null)}
          onFollowUp={onFollowUp}
        />
      )}
    </>
  )
}

function GenUIPreview({ projectId, path, onClose, onFollowUp }: {
  projectId: number
  path: string
  onClose: () => void
  onFollowUp: (prompt: string) => void
}) {
  const [srcdoc, setSrcdoc] = useState<string | null>(null)
  const [err, setErr] = useState("")
  const stateKey = `wxrot-genui:${projectId}:${path}`

  useEffect(() => {
    let alive = true
    fetchFile(projectId, path)
      .then((fc) => {
        if (!alive) return
        let saved: unknown = null
        try { saved = JSON.parse(localStorage.getItem(stateKey) || "null") } catch { /* 忽略 */ }
        // 桥注入在 <head> 前:保证页面脚本执行时 window.wxrot 已就绪
        setSrcdoc(`<!doctype html><html><head>${bridgeScript(saved)}</head>${fc.content.replace(/^<!doctype html>/i, "")}`)
      })
      .catch((e: Error) => alive && setErr(e.message))
    return () => { alive = false }
  }, [projectId, path, stateKey])

  useEffect(() => {
    const onMsg = (e: MessageEvent) => {
      const d = e.data as { __wxrot?: string; data?: Record<string, unknown> } | null
      if (!d?.__wxrot) return
      if (d.__wxrot === "followup") {
        const prompt = String(d.data?.prompt ?? "").trim()
        if (prompt) { onFollowUp(prompt); onClose() }
      } else if (d.__wxrot === "state") {
        try { localStorage.setItem(stateKey, JSON.stringify(d.data ?? null)) } catch { /* 忽略 */ }
      }
    }
    window.addEventListener("message", onMsg)
    return () => window.removeEventListener("message", onMsg)
  }, [onFollowUp, onClose, stateKey])

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-2 md:p-8"
      onClick={onClose}
    >
      <div
        className={cn("flex h-full w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-2xl")}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-border px-3 py-2">
          <span className="truncate font-mono text-[11px] text-muted-foreground">{path}</span>
          <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">预览</span>
          <button
            onClick={onClose}
            className="ml-auto rounded p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            title="关闭"
          >
            <X className="size-4" strokeWidth={1.75} />
          </button>
        </div>
        <div className="min-h-0 flex-1 bg-[#0a0a0a]">
          {err ? (
            <p className="p-4 text-center text-xs text-destructive">读取失败:{err}</p>
          ) : srcdoc == null ? (
            <p className="p-4 text-center text-xs text-muted-foreground">加载中…</p>
          ) : (
            <iframe
              title={path}
              srcDoc={srcdoc}
              sandbox="allow-scripts allow-modals"
              className="h-full w-full border-0"
            />
          )}
        </div>
      </div>
    </div>
  )
}
