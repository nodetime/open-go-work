/** 插件页共享逻辑(desktop/mobile 同源,只分皮):
 *  目录/详情拉取、项目开通切换、文件侧栏挂载;两版 UI 只做渲染,禁止复制逻辑。 */
import { useCallback, useEffect, useState } from "react"
import {
  fetchPackCatalog,
  fetchPackDetail,
  fetchProjectPacks,
  grantPackToProject,
  revokePackFromProject,
  type PackDetail,
  type SkillPack,
} from "@/lib/packsApi"
import type { FileSource } from "@/pages/FilePanel"
import {
  fetchPackFile,
  fetchPackFileGrep,
  fetchPackFileSearch,
  fetchPackFiles,
  mkdirPack,
  removePackEntry,
  savePackFile,
  uploadPackFile,
} from "@/lib/filesApi"

/** 插件页主逻辑:项目选择、目录加载、详情展开、开通切换、文件侧栏挂载。 */
export function usePacksCatalog(onChanged: () => void) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [catalog, setCatalog] = useState<SkillPack[]>([])
  const [owned, setOwned] = useState<string[]>([])
  const [detail, setDetail] = useState<PackDetail | null>(null)
  const [openSkill, setOpenSkill] = useState<string | null>(null)
  // 文件侧边栏:点详情里的「浏览文件」拉起(与对话页同形态),X/切换收起
  const [filesPack, setFilesPack] = useState<string | null>(null)

  /** 点包卡片标题行:拉详情(再点收起)。 */
  function openDetail(name: string) {
    if (detail?.name === name) {
      setDetail(null)
      setOpenSkill(null)
      return
    }
    setDetail(null)
    setOpenSkill(null)
    fetchPackDetail(name)
      .then(setDetail)
      .catch(() => setDetail(null))
  }

  useEffect(() => {
    fetchPackCatalog().then(setCatalog).catch(() => {})
  }, [])

  const loadOwned = useCallback(() => {
    if (projectId == null) {
      setOwned([])
      return
    }
    fetchProjectPacks(projectId)
      .then((ps) => setOwned(ps.map((p) => p.name)))
      .catch(() => {})
  }, [projectId])

  useEffect(loadOwned, [loadOwned])

  /** 开通/撤销当前项目对该包的挂载;401 由全局轮询兜底。 */
  async function toggle(pack: SkillPack) {
    if (projectId == null) return
    try {
      if (owned.includes(pack.name))
        await revokePackFromProject(projectId, pack.name)
      else await grantPackToProject(projectId, pack.name, false)
      loadOwned()
      onChanged()
    } catch {
      /* 401 由全局轮询兜底 */
    }
  }

  return {
    projectId,
    setProjectId,
    catalog,
    owned,
    detail,
    openDetail,
    openSkill,
    setOpenSkill,
    filesPack,
    setFilesPack,
    toggle,
  }
}


/** 插件文件数据源:同一套 FilePanel UI,root 锁插件目录内。 */
export function packFileSource(name: string): FileSource {
  return {
    files: (path: string) => fetchPackFiles(name, path),
    file: (path: string) => fetchPackFile(name, path),
    search: (q: string) => fetchPackFileSearch(name, q),
    grep: (q: string) => fetchPackFileGrep(name, q),
    save: (path: string, content: string) => savePackFile(name, path, content),
    upload: (path: string, f: File) => uploadPackFile(name, path, f),
    mkdir: (path: string) => mkdirPack(name, path),
    remove: (path: string) => removePackEntry(name, path),
  }
}
