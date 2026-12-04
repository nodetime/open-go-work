/** 移动版审批卡(<768px):窄屏优先——纵向堆叠、触控目标≥40px、问题
 *  选项纵向大按钮(description 随行显示,无 hover 只有点按)、提交/取消
 *  吸底(sticky);长文本 break-all/truncate、密度收紧(延续 open-go-work 设计
 *  语言)。逻辑全在 approvalShared,此处只渲染。范例参照 features/mcp/McpCard.mobile。 */
import { useState } from "react"
import { DocViewer } from "@/components/DocViewer"
import type { ApprovalItem } from "@/lib/approvalsApi"
import { cn } from "@/lib/utils"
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

/** 聊天页:热审批卡(移动)——全宽纵向,拇指可达。 */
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
            className="anim-fade-up rounded-xl border border-amber-500/50 bg-accent/5 p-3"
          >
            <div className="flex items-center gap-1.5">
              <Icon className="size-4 shrink-0 text-accent-foreground" strokeWidth={1.75} />
              <span className="shrink-0 text-xs font-medium">{meta.label}</span>
              <span className="min-w-0 truncate font-mono text-[10px] text-muted-foreground/60">
                {a.tool_name}
              </span>
            </div>
            <p className="mt-0.5 text-[10px] text-muted-foreground/60">{meta.hint}</p>

            {a.kind === "plan" && <PlanBody a={a} />}
            {a.kind === "question" && <QuestionBody a={a}
              onAnswer={(message) => decide(a.id, "answer", message)}
              onCancel={() => decide(a.id, "deny", "用户取消了本次提问")} />}
            {a.kind === "permission" && <PermissionBody a={a} />}

            {a.kind !== "question" && (
              <div className="mt-3 space-y-1.5">
                <div className="flex gap-2">
                  <button
                    className="flex h-11 min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg border border-border bg-card text-[13px] transition-colors active:bg-muted"
                    onClick={() => decide(a.id, "allow")}
                  >
                    <Check className="size-4 shrink-0" strokeWidth={1.75} />
                    {a.kind === "plan" ? "批准执行" : "放行"}
                  </button>
                  <button
                    className="flex h-11 min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg border border-border bg-card text-[13px] transition-colors active:bg-muted"
                    onClick={() => decide(a.id, "deny")}
                  >
                    <X className="size-4 shrink-0" strokeWidth={1.75} />
                    拒绝
                  </button>
                </div>
                {msg && <p className="break-all text-[11px] text-destructive">{msg}</p>}
              </div>
            )}
          </section>
        )
      })}

      {done.length > 0 && (
        <p className="break-all px-1 text-[10px] leading-relaxed text-muted-foreground/50">
          {done.map((a) => `${a.tool_name} ${DONE_LABEL[a.status] ?? a.status}`).join(" · ")}
        </p>
      )}
    </div>
  )
}

/** 计划正文(移动):首屏摘要可滚,「查看完整计划」整行大点按区。 */
function PlanBody({ a }: { a: ApprovalItem }) {
  const plan = planText(a)
  const [viewer, setViewer] = useState(false)
  const head = planHead(plan)
  return (
    <div className="mt-2">
      <pre className="max-h-36 overflow-y-auto whitespace-pre-wrap break-all rounded-lg border border-border bg-muted/30 p-2.5 font-mono text-[11px] leading-relaxed">
        {head}
        {plan.length > head.length ? "\n…" : ""}
      </pre>
      <button
        className="mt-1 flex min-h-10 w-full items-center gap-1.5 rounded-lg px-1 text-xs text-muted-foreground transition-colors active:text-foreground"
        onClick={() => setViewer(true)}
      >
        <FileText className="size-3.5 shrink-0" strokeWidth={1.75} />
        查看完整计划
      </button>
      {viewer && (
        <DocViewer title={`计划待批 · ${a.tool_name}`} body={plan} onClose={() => setViewer(false)} />
      )}
    </div>
  )
}

/** 提问两段式(移动):每题选项纵向大按钮(选中高亮、description 随行
 *  显示——移动无 title 悬停),「其他」虚线大按钮;全部答完吸底浮出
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
    <div className="mt-2 space-y-3">
      {questions.map((q, qi) => (
        <div key={qi} className={qa.count > 1 ? "rounded-lg border border-border/60 p-2.5" : ""}>
          {qa.count > 1 && (
            <p className="mb-1 text-[10px] font-medium text-muted-foreground/70">
              问题 {qi + 1}/{qa.count}{q.header ? ` · ${q.header}` : ""}{q.multiSelect ? " · 可多选" : ""}
            </p>
          )}
          <p className="break-words text-[13px] leading-relaxed">
            {q.question}
            {q.multiSelect && (
              <span className="ml-1.5 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">可多选</span>
            )}
          </p>
          <div className="mt-2 space-y-1.5">
            {q.options?.map((o) => {
              const on = q.multiSelect
                ? (multi[qi] ?? []).includes(o.label) && !custom[qi]
                : picked[qi] === o.label && !custom[qi]
              return (
                <button
                  key={o.label}
                  className={cn(
                    "flex min-h-11 w-full flex-col justify-center rounded-lg border px-3 py-2.5 text-left text-[13px] leading-snug transition-colors",
                    on
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-border bg-card text-foreground/85 active:bg-muted",
                  )}
                  onClick={() => (q.multiSelect ? qa.toggle(qi, o.label) : qa.pick(qi, o.label))}
                >
                  <span className="break-words">{q.multiSelect && on ? "✓ " : ""}{o.label}</span>
                  {o.description && (
                    <span className={cn("mt-0.5 block break-words text-[11px] leading-snug", on ? "opacity-80" : "text-muted-foreground")}>
                      {o.description}
                    </span>
                  )}
                </button>
              )
            })}
            <button
              className={cn(
                "flex min-h-11 w-full items-center rounded-lg border border-dashed px-3 text-[13px] transition-colors",
                custom[qi]
                  ? "border-primary bg-primary/10 text-primary"
                  : "border-border text-muted-foreground active:bg-muted",
              )}
              onClick={() => qa.goCustom(qi)}
            >
              ✍ 其他…
            </button>
          </div>
          {custom[qi] && (
            <input
              autoFocus
              className="mt-1.5 h-11 w-full rounded-lg border border-input bg-card px-3 text-[13px] outline-none focus:border-primary/50"
              placeholder="你的回答…"
              value={qa.customText[qi] || ""}
              onChange={(e) => qa.writeCustom(qi, e.target.value)}
            />
          )}
        </div>
      ))}

      {/* 吸底操作条:贴滚动区可视底,拇指直达。ADR-016 D1:常驻——取消
          随时可点(整轮拒绝),提交答完才亮,未答满显示进度 */}
      <div className="sticky bottom-2 z-10 -mx-1 mt-2 flex items-center gap-2 rounded-xl border border-border bg-card/95 px-2 py-2 shadow-lg backdrop-blur">
        <button
          className="flex h-11 min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg bg-primary text-[13px] font-medium text-primary-foreground transition-colors active:opacity-90 disabled:opacity-40"
          disabled={!qa.ready}
          onClick={() => onAnswer(qa.submitMsg())}
        >
          <Check className="size-4 shrink-0" strokeWidth={1.75} />
          {qa.ready
            ? `提交${qa.count > 1 ? `(${qa.count} 题)` : ""}`
            : `已答 ${questions.filter((_, i) => !!qa.answered(i)).length}/${qa.count} 题`}
        </button>
        <button
          className="flex h-11 shrink-0 items-center justify-center rounded-lg border border-border px-4 text-[13px] text-muted-foreground transition-colors active:bg-muted"
          onClick={() => {
            qa.reset()
            onCancel()
          }}
        >
          取消
        </button>
      </div>
    </div>
  )
}

/** 权限请求(移动):参数摘要(首 6 项)纵向全折行。 */
function PermissionBody({ a }: { a: ApprovalItem }) {
  const entries = permissionEntries(a)
  return (
    <ul className="mt-2 space-y-1 font-mono text-[11px] leading-relaxed text-muted-foreground">
      {entries.map(([k, v]) => (
        <li key={k} className="break-all">
          <span className="text-foreground/70">{k}</span>: {String(v).slice(0, 120)}
        </li>
      ))}
    </ul>
  )
}
