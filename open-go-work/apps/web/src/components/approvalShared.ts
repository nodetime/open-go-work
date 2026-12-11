/** 审批卡共享逻辑(desktop/mobile 双版本同源):队列轮询、裁决、逐题
 *  作答状态机与三形态数据整形。两版 UI 只分皮不分逻辑,一律从这里取。
 *
 * plan=ExitPlanMode(批准后同进程续跑);question=AskUserQuestion(点选
 * 代答);permission=写操作逐个放行。无人应答窗口尽自动拒(两段式兜底)。
 * 3s 轮询与 ccLink 同节奏;空队列由 UI 决定整卡不出场。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { onHubChange } from "@/hooks/useHubSocket"
import {
  decideApproval,
  listApprovals,
  type ApprovalItem,
} from "@/lib/approvalsApi"
import {
  FileText,
  HelpCircle,
  ShieldQuestion,
  type LucideIcon,
} from "lucide-react"

/** 三形态元数据:icon + 标签 + 操作提示。 */
export const KIND_META: Record<
  ApprovalItem["kind"],
  { icon: LucideIcon; label: string; hint: string }
> = {
  plan: { icon: FileText, label: "计划待批", hint: "批准后 CC 同进程直接执行" },
  question: { icon: HelpCircle, label: "CC 在问", hint: "点一个选项代答" },
  permission: { icon: ShieldQuestion, label: "请求放行", hint: "写操作逐个批" },
}

/** 已决反馈文案(队列尾部一行小字)。 */
export const DONE_LABEL: Record<string, string> = {
  approved: "已批准",
  denied: "已拒绝",
  timeout: "超时自动拒",
}

/** 审批队列:3s 轮询 + 裁决。挂在分流层——视口切换只换皮,轮询与
 *  裁决态不重挂不丢(与 chat 页「逻辑不重挂」同一设计)。 */
export function useApprovalQueue(sessionId?: string | null) {
  const [items, setItems] = useState<ApprovalItem[]>([])
  const [msg, setMsg] = useState("")

  const load = useCallback(() => {
    listApprovals(sessionId)
      .then((r) => setItems(r.approvals))
      .catch(() => {}) // 轮询失败静默:下次再试
  }, [sessionId])

  // items 的 ref 镜像:降档判定读它——items 绝不能进下面的 effect deps
  // (load→setItems→新数组→effect 重跑→又 load 的死循环,2026-12-11 线上
  // 实测打到 193 req/s,教训:改轮询代码必须网络复测后再发版)
  const itemsRef = useRef(items)
  itemsRef.current = items

  useEffect(() => {
    load()
    // 2026-12-11 网络 20 倍:/ws/hub 指纹(审批队列 id)变化即推,这里收到
    // 立即拉——轮询退位 60s 对账(隐藏仍整跳;裁决后的刷新由 decide 自调)
    const t = window.setInterval(() => {
      if (!document.hidden) load()
    }, 60000)
    const offHub = onHubChange(load)
    return () => {
      window.clearInterval(t)
      offHub()
    }
  }, [load])

  /** 裁决:allow / deny / answer(代答,message 为用户选择);失败亮 msg。 */
  const decide = useCallback(
    (id: number, verdict: "allow" | "deny" | "answer", message = "") => {
      decideApproval(id, verdict, message)
        .then(() => {
          setMsg("")
          load()
        })
        .catch((e: Error) => setMsg(e.message))
    },
    [load],
  )

  const pending = items.filter((x) => x.status === "pending")
  const done = items.filter((x) => x.status !== "pending").slice(0, 3)
  return { msg, pending, done, decide }
}

export type ApprovalQueue = ReturnType<typeof useApprovalQueue>

/* ---------- 三形态数据整形(纯函数,两版共用) ---------- */

export interface QuestionOption {
  label: string
  description?: string
}
export interface ParsedQuestion {
  question: string
  header?: string
  options: QuestionOption[]
  /** 官方 schema 字段:该题可多选(勾多个选项一起提交)。 */
  multiSelect?: boolean
}

/** question 形态:questions 数组缺失/畸形时按无题处理。 */
export function parseQuestions(a: ApprovalItem): ParsedQuestion[] {
  return Array.isArray(a.input.questions)
    ? (a.input.questions as ParsedQuestion[])
    : []
}

/** plan 形态正文:非字符串兜底 JSON 全文。 */
export function planText(a: ApprovalItem): string {
  return typeof a.input.plan === "string" ? a.input.plan : JSON.stringify(a.input)
}

/** permission 形态参数摘要:首 6 项。 */
export function permissionEntries(a: ApprovalItem): [string, unknown][] {
  return Object.entries(a.input).slice(0, 6)
}

/** 计划首屏摘要:首 8 行,余下点开全文沉浸读。 */
export function planHead(plan: string): string {
  return plan.split("\n").slice(0, 8).join("\n")
}

/* ---------- 问题卡逐题作答状态机 ---------- */

/** 提问两段式的作答态:每题独立(多题各自作答)——picked=选中选项;
 *  custom=走「其他」自由作答。每题自动注入「其他」口:模型的选项不一定
 *  覆盖真实意图,用户原话永远可达。全部答完 ready 才亮提交;提交才代答,
 *  取消发 CC 原生「用户取消」语义(deny+message,模型知道是你反悔不是
 *  超时)。草稿随皮走:视口切换重选一次,代价可接受。 */
export function useQuestionAnswers(questions: ParsedQuestion[]) {
  const [picked, setPicked] = useState<(string | null)[]>([])
  const [multi, setMulti] = useState<string[][]>([]) // multiSelect 题的勾选列表
  const [custom, setCustom] = useState<boolean[]>([])
  const [customText, setCustomText] = useState<string[]>([])

  const pick = (qi: number, label: string) => {
    setPicked((p) => {
      const x = [...p]
      x[qi] = label
      return x
    })
    setCustom((c) => {
      const x = [...c]
      x[qi] = false
      return x
    })
  }
  /** 多选题:勾/反勾一个选项,与其他勾选并存;走「其他」清全部勾选。 */
  const toggle = (qi: number, label: string) => {
    setMulti((m) => {
      const x = [...m]
      const cur = x[qi] ?? []
      x[qi] = cur.includes(label) ? cur.filter((l) => l !== label) : [...cur, label]
      return x
    })
    setCustom((c) => {
      const x = [...c]
      x[qi] = false
      return x
    })
  }
  const goCustom = (qi: number) => {
    setCustom((c) => {
      const x = [...c]
      x[qi] = true
      return x
    })
    setPicked((p) => {
      const x = [...p]
      x[qi] = null
      return x
    })
    setMulti((m) => {
      const x = [...m]
      x[qi] = []
      return x
    })
  }
  const writeCustom = (qi: number, text: string) =>
    setCustomText((t) => {
      const x = [...t]
      x[qi] = text
      return x
    })
  const reset = () => {
    setPicked([])
    setMulti([])
    setCustom([])
    setCustomText([])
  }

  const count = questions.length
  const answered = (qi: number) =>
    custom[qi]
      ? `用户回答:${(customText[qi] || "").trim()}`
      : questions[qi]?.multiSelect
        ? (multi[qi] ?? []).length
          ? `用户已选择:${(multi[qi] ?? []).join("、")}`
          : ""
        : picked[qi]
          ? `用户已选择:${picked[qi]}`
          : ""
  // 空题防误:questions 缺失时不亮提交(原版空数组 every 为 true 的洞)
  const ready = count > 0 && questions.every((_, i) => !!answered(i))
  const submitMsg = () =>
    count === 1
      ? answered(0)
      : "用户已逐题回答:\n" +
        questions
          .map(
            (q, i) =>
              `${i + 1}. [${q.header || q.question.slice(0, 12)}] ${answered(i).replace(/^用户(已选择|回答):/, "")}`,
          )
          .join("\n")

  return { picked, multi, custom, customText, count, answered, pick, toggle, goCustom, writeCustom, reset, ready, submitMsg }
}
