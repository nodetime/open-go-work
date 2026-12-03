/** 自动任务页共享逻辑(desktop/mobile 同源,只分皮):
 *  任务列表加载、新建/编辑(指令/脚本两形态,共用一块表单面板)、
 *  启停/删除/立即执行与执行历史展开;两版 UI 只做渲染,禁止复制逻辑。 */
import { useCallback, useEffect, useState } from "react"
import {
  createJob,
  deleteJob,
  listJobs,
  listRuns,
  listScripts,
  runNow,
  toggleJob,
  updateJob,
  type CronJobItem,
  type CronRunItem,
  type ScriptItem,
} from "@/lib/scheduleApi"

/** 新建表单空态(创建成功后也复位到这里)。 */
export const EMPTY_FORM = {
  name: "",
  cron: "30 8 * * *",
  prompt: "",
  packs: "",
  kind: "prompt" as "prompt" | "script",
}

export type ScheduleFormState = typeof EMPTY_FORM

/** 自动任务页主逻辑。 */
export function useSchedules() {
  const [jobs, setJobs] = useState<CronJobItem[]>([])
  const [err, setErr] = useState("")
  const [openId, setOpenId] = useState<number | null>(null)
  const [runs, setRuns] = useState<CronRunItem[]>([])
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<CronJobItem | null>(null)
  const [scripts, setScripts] = useState<ScriptItem[]>([])
  const [form, setForm] = useState<ScheduleFormState>(EMPTY_FORM)

  const reload = useCallback(() => {
    listJobs()
      .then(setJobs)
      .catch((e: Error) => setErr(e.message))
  }, [])

  useEffect(() => {
    reload()
  }, [reload])

  /** 单字段更新(受控输入通用)。 */
  const setField = <K extends keyof ScheduleFormState>(k: K, v: ScheduleFormState[K]) =>
    setForm((prev) => ({ ...prev, [k]: v }))

  /** 切换任务形态(指令/脚本)时清空 prompt——脚本名与指令语义不通用。 */
  const setKind = (kind: "prompt" | "script") =>
    setForm((prev) => ({ ...prev, kind, prompt: "" }))

  const onToggle = (job: CronJobItem) => {
    toggleJob(job.id, !job.enabled)
      .then(() => reload())
      .catch((e: Error) => setErr(e.message))
  }

  const onDelete = (job: CronJobItem) => {
    if (!window.confirm(`删除任务「${job.name}」及其执行历史?不可恢复。`)) return
    deleteJob(job.id)
      .then(() => reload())
      .catch((e: Error) => setErr(e.message))
  }

  /** 展开/收起执行历史(开新卡即拉新数据)。 */
  const onOpen = (job: CronJobItem) => {
    if (openId === job.id) {
      setOpenId(null)
      return
    }
    setOpenId(job.id)
    listRuns(job.id)
      .then(setRuns)
      .catch((e: Error) => setErr(e.message))
  }

  /** 提交表单:编辑态走 PUT,新建走 POST(共用一块面板)。 */
  const onSubmit = () => {
    setErr("")
    const body = {
      name: form.name.trim(),
      cron: form.cron.trim(),
      prompt: form.prompt.trim(),
      packs: form.packs.split(/[,，\s]+/).filter(Boolean),
      kind: form.kind,
    }
    const done = () => {
      setAdding(false)
      setEditing(null)
      setForm(EMPTY_FORM)
      reload()
    }
    if (editing) {
      updateJob(editing.id, body)
        .then(done)
        .catch((e: Error) => setErr(e.message))
    } else {
      createJob(body)
        .then(done)
        .catch((e: Error) => setErr(e.message))
    }
  }

  /** 打开新建面板时懒加载可绑定脚本(脚本形态下拉源,只拉一次)。 */
  const onAddOpen = (open: boolean) => {
    setAdding(open)
    if (!open) {
      setEditing(null)
      setForm(EMPTY_FORM)
      return
    }
    setEditing(null) // 从编辑切新建:表单复位空态
    setForm(EMPTY_FORM)
    if (scripts.length === 0) {
      listScripts()
        .then(setScripts)
        .catch(() => setScripts([]))
    }
  }

  /** 编辑现有任务:表单灌入现有值,展开同一块面板(标题与按钮随之切换)。 */
  const onEditOpen = (job: CronJobItem) => {
    setErr("")
    setEditing(job)
    setForm({
      name: job.name,
      cron: job.cron,
      prompt: job.prompt,
      packs: job.packs.join(","),
      kind: job.kind === "script" ? "script" : "prompt",
    })
    setOpenId(null)
    setAdding(true)
    if (scripts.length === 0) {
      listScripts()
        .then(setScripts)
        .catch(() => setScripts([]))
    }
  }

  const onRunNow = (job: CronJobItem) => {
    runNow(job.id)
      .then(() => setErr(`已触发「${job.name}」,稍后点历史看结果`))
      .catch((e: Error) => setErr(e.message))
  }

  return {
    jobs,
    err,
    openId,
    runs,
    adding,
    editing,
    scripts,
    form,
    setField,
    setKind,
    onAddOpen,
    onEditOpen,
    onSubmit,
    onOpen,
    onToggle,
    onDelete,
    onRunNow,
  }
}
