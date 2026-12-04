/** 桌面版审批卡:现有布局收编(对话页消息流内嵌)——计划/问题/权限
 *  三形态,小字号高密度、hover 提示走 title。逻辑全在 approvalShared,
 *  此处只渲染。范例参照 features/mcp/McpCard.desktop。 */
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DocViewer } from "@/components/DocViewer"
import type { ApprovalItem } from "@/lib/approvalsApi"
import { Check, FileText, X } from "lucide-react"
import {
  DONE_LABEL,
  KIND_META,
  parseQuestions,
  permissionEntries,
  planHead,
  planText,
  useQuestionAnswers,
  type ApprovalQueue,
} from "@/components/approvalShared"

/** 聊天页:热审批卡——桥递来的 CC 计划/提问/权限,人在场即可点。 */
export function ApprovalCard({ queue }: { queue: ApprovalQueue }) {
  const { msg, pending, done, decide } = queue
  if (pending.length === 0 && done.length === 0) return null

  return (
    <div className="w-full space-y-2">
      {pending.map((a) => {
        const meta = KIND_META[a.kind]
        const Icon = meta.icon
        return (
          <section
            key={a.id}
            className="anim-fade-up rounded-lg border border-amber-500/50 bg-accent/5 p-3"
          >
            <div className="flex items-center gap-2">
              <Icon className="size-4 shrink-0 text-accent-foreground" strokeWidth={1.75} />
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

/** 计划正文(桌面):默认首屏摘要,点开 DocViewer 沉浸读全文(markdown 渲染)。 */
function PlanBody({ a }: { a: ApprovalItem }) {
  const plan = planText(a)
  const [viewer, setViewer] = useState(false)
  const head = planHead(plan)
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

/** 提问两段式(桌面):点选项/填其他 → 只标记选中(高亮),底部亮
 *  「提交 / 取消」。作答状态机在 approvalShared。 */
function QuestionBody({ a, onAnswer, onCancel }: {
  a: ApprovalItem
  onAnswer: (message: string) => void
  onCancel: () => void
}) {
  const questions = parseQuestions(a)
  const qa = useQuestionAnswers(questions)
  const { picked, multi, custom } = qa
  return (
    <div className="mt-2 space-y-2.5">
      {questions.map((q, qi) => (
        <div key={qi} className={qa.count > 1 ? "rounded-md border border-border/60 p-2" : ""}>
          {qa.count > 1 && (
            <p className="mb-1 text-[10px] font-medium text-muted-foreground/70">
              问题 {qi + 1}/{qa.count}{q.header ? ` · ${q.header}` : ""}{q.multiSelect ? " · 可多选" : ""}
            </p>
          )}
          <p className="text-xs">
            {q.question}
            {q.multiSelect && (
              <span className="ml-1.5 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">可多选</span>
            )}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {q.options?.map((o) => q.multiSelect ? (
              <Button key={o.label}
                variant={(multi[qi] ?? []).includes(o.label) && !custom[qi] ? "default" : "outline"}
                size="sm" className="h-7 text-xs" title={o.description}
                onClick={() => qa.toggle(qi, o.label)}>
                {(multi[qi] ?? []).includes(o.label) ? "✓ " : ""}{o.label}
              </Button>
            ) : (
              <Button key={o.label}
                variant={picked[qi] === o.label && !custom[qi] ? "default" : "outline"}
                size="sm" className="h-7 text-xs" title={o.description}
                onClick={() => qa.pick(qi, o.label)}>
                {o.label}
              </Button>
            ))}
            <Button variant={custom[qi] ? "default" : "ghost"} size="sm"
              className="h-7 border border-dashed border-border text-xs text-muted-foreground"
              title="选项都不合适?自己写答案"
              onClick={() => qa.goCustom(qi)}>
              ✍ 其他…
            </Button>
          </div>
          {custom[qi] && (
            <input
              autoFocus
              className="mt-1.5 h-7 w-full rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
              placeholder="你的回答…"
              value={qa.customText[qi] || ""}
              onChange={(e) => qa.writeCustom(qi, e.target.value)}
            />
          )}
        </div>
      ))}
      {/* ADR-016 D1:按钮常驻——取消随时可点(整轮拒绝,CC 原生同语义);
          提交常驻但答完才亮,进度可感知 */}
      <div className="flex items-center gap-1.5 border-t border-dashed border-border pt-2">
        <Button size="sm" className="h-7 text-xs" disabled={!qa.ready}
          onClick={() => onAnswer(qa.submitMsg())}>
          <Check className="size-3" strokeWidth={1.75} />
          提交{qa.count > 1 ? `(${qa.count} 题)` : ""}
        </Button>
        <Button variant="outline" size="sm" className="h-7 text-xs"
          onClick={() => {
            qa.reset(); onCancel()
          }}>
          <X className="size-3" strokeWidth={1.75} /> 取消
        </Button>
        <span className="text-[10px] text-muted-foreground/60">
          {qa.count > 1
            ? (qa.ready ? "逐题已答,一次提交" : `已答 ${questions.filter((_, i) => !!qa.answered(i)).length}/${qa.count} 题`)
            : custom[0] ? "自由作答" : `已选:${picked[0] ?? "—"}`}
        </span>
      </div>
    </div>
  )
}

/** 权限请求(桌面):工具名 + 参数摘要(首 6 项)。 */
function PermissionBody({ a }: { a: ApprovalItem }) {
  const entries = permissionEntries(a)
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
