/** 项目页共享逻辑(desktop/mobile 同源,只分皮):
 *  新建/git 导入表单、项目详情(技能包挂载/计划目录/流水/用量/删除);
 *  两版 UI 只做渲染,禁止复制逻辑。 */
import { useCallback, useEffect, useState } from "react"
import { fetchMessages, type MessageRecord } from "@/lib/api"
import { importProject } from "@/lib/gitApi"
import { fetchMachines } from "@/lib/machinesApi"
import { ApiRequestError, SERVER_MACHINE_ID, type Machine } from "@/lib/machines"
import {
  createProject,
  deleteObservability,
  deleteProject,
  fetchObservability,
  reseedProjectTemplate,
  fetchPlanDir,
  savePlanDir,
  selectProject,
  toggleObservability,
  type ObservabilityState,
  type Project,
} from "@/lib/projectsApi"
import {
  fetchProjectPacks,
  grantPackToProject,
  revokePackFromProject,
  type SkillPack,
} from "@/lib/packsApi"
import { fetchUsage, type UsageRow } from "@/lib/usageApi"

/** 页面入参(App.tsx 注入:项目列表 + 选中态 + 变更回调)。 */
export interface ProjectsPageProps {
  projects: Project[]
  selected: number | null
  onSelect: (id: number | null) => void
  onChanged: () => void
}

/** 页面壳逻辑:新建区开关 + 当前项目派生 + sender 去重(表单预填用)。 */
export function useProjectsPage(projects: Project[], selected: number | null) {
  const [creating, setCreating] = useState(false)
  const current = projects.find((p) => p.id === selected) ?? null
  const senders = [...new Set(projects.map((p) => p.sender))]
  return {
    current,
    senders,
    creating,
    toggleCreating: () => setCreating((v) => !v),
    closeCreating: () => setCreating(false),
  }
}

/** 新建项目表单逻辑(e021 双名):英文名必填(小写字母/数字/连字符),
 *  中文显示名可选(≤30,缺省 pro-+英文),sender 可选(微信回信地址)。
 *  归属机器默认服务器;远端项目的 cwd 自动拼(2026-12-11 用户点单:少填
 *  一个字段)——选中机器后用 <第一个 work_dir>/<slug> 实时预填,手改后
 *  不再覆盖(切机器重置);留空/相对路径由后端兜底补全,天然在白名单内。 */
const SLUG_RE = /^[a-z0-9][a-z0-9-]{0,47}$/

export function useNewProjectForm(
  senders: string[],
  onDone: () => void,
  machines: Machine[] = [],
) {
  const [sender, setSender] = useState(senders[0] ?? "")
  const [slug, setSlug] = useState("")
  const [name, setName] = useState("")
  const [machineId, setMachineId] = useState(SERVER_MACHINE_ID)
  const [cwd, setCwd] = useState("")
  const [cwdDirty, setCwdDirty] = useState(false)
  const [msg, setMsg] = useState("")
  const onNode = machineId !== SERVER_MACHINE_ID
  const workRoot = machines.find((m) => m.id === machineId)?.work_dirs?.[0]
  const autoCwd = workRoot
    ? `${workRoot.replace(/\/+$/, "")}/${slug.trim().toLowerCase()}`
    : ""

  // 未手改时随 slug 联动;切机器重置 dirty(旧手改值对新机器无意义)
  useEffect(() => {
    if (!cwdDirty) setCwd(autoCwd)
  }, [autoCwd, cwdDirty])
  useEffect(() => {
    setCwdDirty(false)
  }, [machineId])

  function editCwd(value: string) {
    setCwdDirty(true)
    setCwd(value)
  }

  async function submit() {
    const s = slug.trim().toLowerCase()
    if (!SLUG_RE.test(s)) {
      setMsg("英文名必填:小写字母/数字/连字符,字母或数字开头")
      return
    }
    if (name.length > 30) {
      setMsg("项目名称最多 30 个字符")
      return
    }
    try {
      await createProject(s, name, {
        sender,
        ...(onNode
          ? {
              nodeId: Number(machineId),
              // 留空/相对路径:后端 resolve_project_cwd 兜底补全
              ...(cwd.trim() ? { cwd: cwd.trim() } : {}),
            }
          : {}),
      })
      onDone()
    } catch (e) {
      const reason = e instanceof ApiRequestError && e.code === "machine_unavailable" ? "所选机器当前不可用:" : ""
      setMsg(e instanceof Error ? `创建失败:${reason}${e.message}` : "创建失败")
    }
  }

  return {
    sender, setSender, slug, setSlug, name, setName,
    machineId, setMachineId, cwd, editCwd, onNode, msg, submit,
  }
}

/** 可选归属机器:服务器恒在首位;已吊销的节点不可选。拉取失败静默退回只有服务器(原行为)。 */
export function useMachineChoices(): Machine[] {
  const [machines, setMachines] = useState<Machine[]>([])
  useEffect(() => {
    let alive = true
    fetchMachines()
      .then((list) => alive && setMachines(list.filter((m) => m.availability !== "unassigned")))
      .catch(() => alive && setMachines([]))
    return () => {
      alive = false
    }
  }, [])
  return machines
}

/** git 导入表单逻辑:clone 到工作区,项目即仓库根——
 *  接 GitHub 的自助版:贴 URL 即得可干活仓库,私仓凭据走本机 git 配置。 */
export function useGitImportForm(onDone: () => void) {
  const [url, setUrl] = useState("")
  const [name, setName] = useState("")
  const [branch, setBranch] = useState("")
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")

  async function doImport() {
    if (!url.trim()) return setMsg("仓库地址必填(https:// 或 git@)")
    setBusy(true)
    setMsg("拉取中,大仓库可能要一两分钟…")
    try {
      const r = await importProject({
        url: url.trim(),
        name: name.trim() || undefined,
        branch: branch.trim() || undefined,
      })
      setMsg(`已导入「${r.project.name}」@ ${r.project.branch}`)
      setTimeout(onDone, 600)
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "导入失败")
      setBusy(false)
      return
    }
    setBusy(false)
  }

  return { url, setUrl, name, setName, branch, setBranch, busy, msg, doImport }
}

/** 项目详情逻辑:技能包挂载、计划目录读写、消息流水、token 用量、删除/设为当前。 */
export function useProjectDetail(project: Project, onChanged: () => void) {
  const [packs, setPacks] = useState<SkillPack[]>([])
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [delMsg, setDelMsg] = useState("")
  // 项目级 CC 计划目录(plansDirectory):空=用全局 fallback;铅笔进编辑
  const [planDir, setPlanDir] = useState("")
  const [planFallback, setPlanFallback] = useState("")
  const [planEditing, setPlanEditing] = useState(false)
  const [planDraft, setPlanDraft] = useState("")
  const [planMsg, setPlanMsg] = useState("")
  // Token 消耗:项目详情一列(桌面 hover / 移动小字看输入输出缓存明细)
  const [usage, setUsage] = useState<UsageRow | null>(null)

  const load = useCallback(() => {
    fetchProjectPacks(project.id).then(setPacks).catch(() => {})
    fetchMessages(undefined, project.id).then(setRecords).catch(() => {})
    fetchPlanDir(project.id)
      .then((r) => {
        setPlanDir(r.plan_dir)
        setPlanFallback(r.fallback)
      })
      .catch(() => {})
  }, [project.id])

  useEffect(load, [load])

  useEffect(() => {
    let alive = true
    fetchUsage()
      .then((r) => {
        if (alive) setUsage(r.projects.find((x) => x.project_id === project.id) ?? null)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [project.id])

  async function del() {
    if (
      !window.confirm(
        `删除项目「${project.name}」?\n将删除全部会话与消息记录;本地工作区移入回收站(data/trash,可找回);远端项目将连根删除机器上的工作目录(不可恢复,需机器在线)。`)
    )
      return
    setDelMsg("删除中…")
    try {
      await deleteProject(project.id)
      onChanged() // 列表刷新后 current 失效自动回到占位
    } catch (e) {
      setDelMsg(e instanceof Error ? e.message : "删除失败") // 409 原因上屏
    }
  }

  // 刷新模板:覆盖重推 AGENTS.md(强确认——CC/用户改过的正文会丢)
  const [seedMsg, setSeedMsg] = useState("")
  async function reseed() {
    if (
      !window.confirm(
        `刷新项目模板「${project.name}」?\nAGENTS.md 会被当前模板覆盖重写(数字员工改过的内容会丢),三流目录补齐缺失项。远端项目需要机器在线。`)
    )
      return
    setSeedMsg("刷新中…")
    try {
      await reseedProjectTemplate(project.id)
      setSeedMsg(`已按模板重写(${new Date().toLocaleTimeString()})`)
    } catch (e) {
      setSeedMsg(e instanceof Error ? e.message : "刷新失败")
    }
  }

  /** 设为当前项目:切换 CC 会话归属。 */
  async function setAsCurrent() {
    await selectProject(project.id, project.sender)
    onChanged()
  }

  /** 计划目录编辑:进入时以现值打底,留空=回退全局默认。 */
  function startPlanEdit() {
    setPlanDraft(planDir)
    setPlanMsg("")
    setPlanEditing(true)
  }
  const cancelPlanEdit = () => setPlanEditing(false)

  async function savePlan() {
    try {
      await savePlanDir(project.id, planDraft.trim())
      setPlanEditing(false)
      setPlanMsg("")
      load()
    } catch (e) {
      setPlanMsg(e instanceof Error ? e.message : "保存失败") // 422 原因上屏
    }
  }

  /** 技能包挂载开关:已挂→摘除,未挂→授予。 */
  async function toggle(pack: SkillPack) {
    const owned = packs.some((p) => p.name === pack.name)
    try {
      if (owned) await revokePackFromProject(project.id, pack.name)
      else await grantPackToProject(project.id, pack.name, false)
      load()
    } catch {
      /* 401 由全局轮询兜底 */
    }
  }

  return {
    ...useObservability(project?.id ?? null),
    packs,
    records,
    usage,
    delMsg,
    seedMsg,
    reseed,
    planDir,
    planFallback,
    planEditing,
    planDraft,
    setPlanDraft,
    planMsg,
    del,
    setAsCurrent,
    startPlanEdit,
    cancelPlanEdit,
    savePlan,
    toggle,
  }
}

/** 可观测开关逻辑:状态拉取 + 一键开关(离线置灰提示,不报错弹窗)。 */
export function useObservability(projectId: number | null) {
  const [state, setState] = useState<ObservabilityState | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")

  const load = useCallback(() => {
    if (projectId == null) return
    fetchObservability(projectId).then(setState).catch(() => setState(null))
  }, [projectId])
  useEffect(load, [load])

  async function toggle() {
    if (projectId == null || !state || busy) return
    setBusy(true)
    setMsg("")
    try {
      setState(await toggleObservability(projectId, !state.enabled))
      setMsg(state.enabled ? "已关闭(历史数据保留)" : "已开启,下一轮对话起生效")
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "操作失败")
    } finally {
      setBusy(false)
    }
  }

  /** 一键删除:远端 Langfuse 项目与密钥一并清除,锚清零可随时重开。 */
  async function remove() {
    if (projectId == null || busy) return
    setBusy(true)
    setMsg("")
    try {
      setState(await deleteObservability(projectId))
      setMsg("已删除(Langfuse 项目与密钥一并清除,可重新开启)")
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "删除失败")
    } finally {
      setBusy(false)
    }
  }
  return { obs: state, obsBusy: busy, obsMsg: msg, obsToggle: toggle, obsDelete: remove }
}
