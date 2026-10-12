import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { DocViewer } from "@/components/DocViewer"
import {
  decideApproval,
  listApprovals,
  type ApprovalItem,
} from "@/lib/approvalsApi"
import { Check, FileText, HelpCircle, ShieldQuestion, X } from "lucide-react"

/** 聊天页:热审批卡——桥递来的 CC 计划/提问/权限,人在场即可点。
 *
 * plan=ExitPlanMode(批准后同进程续跑);question=AskUserQuestion(点选代答);
 * permission=写操作逐个放行。无人应答窗口尽自动拒(两段式兜底)。
 * 3s 轮询与 ccLink 同节奏;空队列整卡不出场。
 */

const KIND_META = {
  plan: { icon: FileText, label: "计划待批", hint: "批准后 CC 同进程直接执行" },
  question: { icon: HelpCircle, label: "CC 在问", hint: "点一个选项代答" },
  permission: { icon: ShieldQuestion, label: "请求放行", hint: "写操作逐个批" },
} as const

const DONE_LABEL: Record<string, string> = {
  approved: "已批准",
  denied: "已拒绝",
  timeout: "超时自动拒",
}

export function ApprovalCard() {
  const [items, setItems] = useState<ApprovalItem[]>([])
  const [msg, setMsg] = useState("")

  const load = useCallback(() => {
    listApprovals()
      .then((r) => setItems(r.approvals))
      .catch(() => {}) // 轮询失败静默:下次再试
  }, [])

  useEffect(() => {
    load()
    const t = window.setInterval(load, 3000)
    return () => window.clearInterval(t)
  }, [load])

  const decide = (id: number, verdict: "allow" | "deny" | "answer", message = "") => {
    decideApproval(id, verdict, message)
      .then(() => {
        setMsg("")
        load()
      })
      .catch((e: Error) => setMsg(e.message))
  }

  const pending = items.filter((x) => x.status === "pending")
  const done = items.filter((x) => x.status !== "pending").slice(0, 3)
  if (pending.length === 0 && done.length === 0) return null

  return (
    <div className="w-full space-y-2">
      {pending.map((a) => {
        const meta = KIND_META[a.kind]
        const Icon = meta.icon
        return (
          <section
            key={a.id}
            className="rounded-lg border border-amber-500/50 bg-amber-500/5 p-3"
          >
            <div className="flex items-center gap-2">
              <Icon className="size-4 shrink-0 text-amber-600 dark:text-amber-400" strokeWidth={1.75} />
              <span className="text-xs font-medium">{meta.label}</span>
              <span className="font-mono text-[10px] text-muted-foreground/60">{a.tool_name}</span>
              <span className="ml-auto text-[10px] text-muted-foreground/60">{meta.hint}</span>
            </div>

            {a.kind === "plan" && <PlanBody a={a} />}
            {a.kind === "question" && <QuestionBody a={a} onAnswer={(message) =>
              decide(a.id, "answer", message)} />}
            {a.kind === "permission" && <PermissionBody a={a} />}

            {a.kind !== "question" && (
              <div className="mt-2.5 flex items-center gap-2">
                <Button variant="outline" size="sm" className="h-7 text-xs"
                  onClick={() => decide(a.id, "allow")}>
                  <Check className="size-3" strokeWidth={1.75} />
                  {a.kind === "plan" ? "批准执行" : "放行"}
                </Button>
                <Button variant="outline" size="sm" className="h-7 text-xs"
                  onClick={() => decide(a.id, "deny")}>
                  <X className="size-3" strokeWidth={1.75} />
                  拒绝
                </Button>
                {msg && <span className="text-[11px] text-destructive">{msg}</span>}
              </div>
            )}
          </section>
        )
      })}

      {done.length > 0 && (
        <p className="px-1 text-[10px] text-muted-foreground/50">
          {done.map((a) => `${a.tool_name} ${DONE_LABEL[a.status] ?? a.status}`).join(" · ")}
        </p>
      )}
    </div>
  )
}

/** 计划正文:默认首屏摘要,点开 DocViewer 沉浸读全文(markdown 渲染)。 */
function PlanBody({ a }: { a: ApprovalItem }) {
  const plan = typeof a.input.plan === "string" ? a.input.plan : JSON.stringify(a.input)
  const [viewer, setViewer] = useState(false)
  const head = plan.split("\n").slice(0, 8).join("\n")
  return (
    <div className="mt-2">
      <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap rounded-md border border-border bg-muted/30 p-2 font-mono text-[11px] leading-relaxed">
        {head}
        {plan.length > head.length ? "\n…" : ""}
      </pre>
      <button
        className="mt-1 flex items-center gap-0.5 text-[11px] text-muted-foreground hover:text-foreground"
        onClick={() => setViewer(true)}
      >
        <FileText className="size-3" strokeWidth={1.75} />
        查看完整计划
      </button>
      {viewer && (
        <DocViewer title={`计划待批 · ${a.tool_name}`} body={plan} onClose={() => setViewer(false)} />
      )}
    </div>
  )
}

/** 提问选项:点击即代答(deny+message 语义,模型照选执行)。
 * 每题自动注入「其他」自由作答口——模型的选项不一定覆盖真实意图,
 * 用户原话永远可达(工程注入,前端职责)。 */
function QuestionBody({ a, onAnswer }: { a: ApprovalItem; onAnswer: (message: string) => void }) {
  interface Q { question: string; options: { label: string; description?: string }[] }
  const questions = Array.isArray(a.input.questions) ? (a.input.questions as Q[]) : []
  return (
    <div className="mt-2 space-y-2">
      {questions.map((q, i) => (
        <div key={i}>
          <p className="text-xs">{q.question}</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {q.options?.map((o) => (
              <Button key={o.label} variant="outline" size="sm" className="h-7 text-xs"
                title={o.description}
                onClick={() => onAnswer(`用户已选择:${o.label}`)}>
                {o.label}
              </Button>
            ))}
            <OtherAnswer onAnswer={onAnswer} />
          </div>
        </div>
      ))}
    </div>
  )
}

/** 「其他」自由作答:点开输入,原话作为答案代答。 */
function OtherAnswer({ onAnswer }: { onAnswer: (message: string) => void }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState("")
  const submit = () => {
    const t = text.trim()
    if (!t) return
    onAnswer(`用户回答:${t}`)
    setEditing(false)
    setText("")
  }
  if (!editing) {
    return (
      <Button variant="ghost" size="sm" className="h-7 border border-dashed border-border text-xs text-muted-foreground"
        title="选项都不合适?自己写答案"
        onClick={() => setEditing(true)}>
        ✍ 其他…
      </Button>
    )
  }
  return (
    <div className="flex w-full items-center gap-1.5">
      <input
        autoFocus
        className="h-7 flex-1 rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
        placeholder="你的回答…"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit()
          if (e.key === "Escape") setEditing(false)
        }}
      />
      <Button variant="outline" size="sm" className="h-7 text-xs" onClick={submit}>
        提交
      </Button>
    </div>
  )
}

/** 权限请求:工具名 + 参数摘要(首 6 项)。 */
function PermissionBody({ a }: { a: ApprovalItem }) {
  const entries = Object.entries(a.input).slice(0, 6)
  return (
    <ul className="mt-2 space-y-0.5 font-mono text-[11px] text-muted-foreground">
      {entries.map(([k, v]) => (
        <li key={k} className="truncate">
          <span className="text-foreground/70">{k}</span>: {String(v).slice(0, 120)}
        </li>
      ))}
    </ul>
  )
}
