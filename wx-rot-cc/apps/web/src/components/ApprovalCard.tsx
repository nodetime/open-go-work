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
            {a.kind === "question" && <QuestionBody a={a}
              onAnswer={(message) => decide(a.id, "answer", message)}
              onCancel={() => decide(a.id, "deny", "用户取消了本次提问")} />}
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

/** 提问两段式:点选项/填其他 → 只标记选中(高亮),底部浮出
 *  「提交 / 取消」——提交才代答,取消发 CC 原生「用户取消」语义
 *  (deny+message,模型知道是你反悔不是超时)。每题自动注入「其他」
 *  自由作答口:模型的选项不一定覆盖真实意图,用户原话永远可达。 */
function QuestionBody({ a, onAnswer, onCancel }: {
  a: ApprovalItem
  onAnswer: (message: string) => void
  onCancel: () => void
}) {
  interface Q { question: string; header?: string; options: { label: string; description?: string }[] }
  const questions = Array.isArray(a.input.questions) ? (a.input.questions as Q[]) : []
  const n = questions.length
  // 每题独立状态(多题可各自作答):picked=选中选项;custom=走「其他」
  const [picked, setPicked] = useState<(string | null)[]>([])
  const [custom, setCustom] = useState<boolean[]>([])
  const [customText, setCustomText] = useState<string[]>([])
  const pick = (qi: number, label: string) => {
    setPicked((p) => { const x = [...p]; x[qi] = label; return x })
    setCustom((c) => { const x = [...c]; x[qi] = false; return x })
  }
  const goCustom = (qi: number) => {
    setCustom((c) => { const x = [...c]; x[qi] = true; return x })
    setPicked((p) => { const x = [...p]; x[qi] = null; return x })
  }
  const answered = (qi: number) =>
    custom[qi] ? `用户回答:${(customText[qi] || "").trim()}` : picked[qi] ? `用户已选择:${picked[qi]}` : ""
  const ready = questions.every((_, i) => !!answered(i))
  const submitMsg = () =>
    n === 1
      ? answered(0)
      : "用户已逐题回答:\n" + questions.map((q, i) =>
          `${i + 1}. [${q.header || q.question.slice(0, 12)}] ${answered(i).replace(/^用户(已选择|回答):/, "")}`
        ).join("\n")
  return (
    <div className="mt-2 space-y-2.5">
      {questions.map((q, qi) => (
        <div key={qi} className={n > 1 ? "rounded-md border border-border/60 p-2" : ""}>
          {n > 1 && (
            <p className="mb-1 text-[10px] font-medium text-muted-foreground/70">
              问题 {qi + 1}/{n}{q.header ? ` · ${q.header}` : ""}
            </p>
          )}
          <p className="text-xs">{q.question}</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {q.options?.map((o) => (
              <Button key={o.label}
                variant={picked[qi] === o.label && !custom[qi] ? "default" : "outline"}
                size="sm" className="h-7 text-xs" title={o.description}
                onClick={() => pick(qi, o.label)}>
                {o.label}
              </Button>
            ))}
            <Button variant={custom[qi] ? "default" : "ghost"} size="sm"
              className="h-7 border border-dashed border-border text-xs text-muted-foreground"
              title="选项都不合适?自己写答案"
              onClick={() => goCustom(qi)}>
              ✍ 其他…
            </Button>
          </div>
          {custom[qi] && (
            <input
              autoFocus
              className="mt-1.5 h-7 w-full rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
              placeholder="你的回答…"
              value={customText[qi] || ""}
              onChange={(e) => setCustomText((t) => { const x = [...t]; x[qi] = e.target.value; return x })}
            />
          )}
        </div>
      ))}
      {ready && (
        <div className="flex items-center gap-1.5 border-t border-dashed border-border pt-2">
          <Button size="sm" className="h-7 text-xs" onClick={() => onAnswer(submitMsg())}>
            <Check className="size-3" strokeWidth={1.75} />
            提交{n > 1 ? `(${n} 题)` : ""}
          </Button>
          <Button variant="outline" size="sm" className="h-7 text-xs"
            onClick={() => {
              setPicked([]); setCustom([]); setCustomText([]); onCancel()
            }}>
            <X className="size-3" strokeWidth={1.75} /> 取消
          </Button>
          <span className="text-[10px] text-muted-foreground/60">
            {n > 1 ? "逐题已答,一次提交" : custom[0] ? "自由作答" : `已选:${picked[0]}`}
          </span>
        </div>
      )}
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
