/** 附件图片 blob URL 的模块级 LRU 缓存——消息流已虚拟化(VirtualTurns 只挂
 *  可见±8 行),旧实现每次挂载都全量 fetch + createObjectURL、卸载即 revoke,
 *  滚动回来等于重新下载整图。本模块接管 blob URL 生命周期:命中零网络复用,
 *  总 blob 量超 50MB 逐最旧淘汰(revokeObjectURL)。
 *
 *  零 alias 依赖:fetch / createObjectURL / revokeObjectURL / 鉴权 key 全部走
 *  可覆写的 assetCacheDeps,node --test 可直跑纯逻辑用例(tests/assetCache.test.ts)。 */

/** asset 接口的最小结构面(真 Response 天然满足;窄化是为了测试能注入假实现) */
export interface AssetFetchResult {
  ok: boolean
  status: number
  blob(): Promise<{ size: number }>
  headers: { get(name: string): string | null }
}

/** 缓存条目:blob: 链接 + 字节数(50MB 总量口径)+ 来源标注(X-Attach-Source 头) */
export interface AssetEntry {
  url: string
  blobSize: number
  source: string
}

/** 可覆写依赖:生产默认走浏览器原生;测试注入假实现。 */
export const assetCacheDeps = {
  /** 鉴权 key(X-Admin-Key 头的值)——由接入方(shared.tsx 的 useAssetBlob)注入 getKey */
  getAdminKey: (): string => "",
  /** 请求写法与 shared.tsx 原 useAssetBlob 完全一致:path 参数 + X-Admin-Key 鉴权头 */
  fetchAsset: (path: string): Promise<AssetFetchResult> =>
    fetch(`/api/asset?path=${encodeURIComponent(path)}`, {
      headers: { "X-Admin-Key": assetCacheDeps.getAdminKey() },
    }),
  /** 浏览器路径传入的必为真 Blob,此处窄化类型仅为让测试免强转 */
  createObjectURL: (blob: { size: number }): string => URL.createObjectURL(blob as Blob),
  revokeObjectURL: (url: string): void => URL.revokeObjectURL(url),
}

const MAX_TOTAL_BYTES = 50 * 1024 * 1024 // 总 blob 量上限 50MB

/** LRU 主存:Map 迭代序 = 插入序,首键最旧;命中/写入都移到末尾(最新端) */
const cache = new Map<string, AssetEntry>()
let totalBytes = 0
/** 并发去重:同 path 的在途 Promise 共享一次 fetch */
const inflight = new Map<string, Promise<AssetEntry>>()

/** LRU 提鲜:删掉重插,挪到最新端 */
function touch(path: string, entry: AssetEntry): void {
  cache.delete(path)
  cache.set(path, entry)
}

/** 超限逐最旧淘汰并 revoke;唯一条目不淘汰(避免调用方拿到已 revoke 的 url) */
function evictOverLimit(): void {
  while (totalBytes > MAX_TOTAL_BYTES && cache.size > 1) {
    const oldest = cache.keys().next().value
    if (oldest === undefined) break
    const entry = cache.get(oldest)
    if (!entry) break
    cache.delete(oldest)
    totalBytes -= entry.blobSize
    assetCacheDeps.revokeObjectURL(entry.url)
  }
}

/** 核心:命中直接返回(LRU 提鲜);未命中 fetch → createObjectURL → 入缓存 → 按需淘汰 */
function loadAsset(path: string): Promise<AssetEntry> {
  const hit = cache.get(path)
  if (hit) {
    touch(path, hit)
    return Promise.resolve(hit)
  }
  let pending = inflight.get(path)
  if (!pending) {
    pending = (async () => {
      const r = await assetCacheDeps.fetchAsset(path)
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const blob = await r.blob()
      const entry: AssetEntry = {
        url: assetCacheDeps.createObjectURL(blob),
        blobSize: blob.size,
        source: r.headers.get("X-Attach-Source") || "",
      }
      cache.set(path, entry)
      totalBytes += entry.blobSize
      evictOverLimit()
      return entry
    })().finally(() => inflight.delete(path))
    inflight.set(path, pending)
  }
  return pending
}

/** 取附件 blob URL:命中零网络,未命中走一次 fetch(50MB LRU 接管生命周期,调用方不要 revoke) */
export async function getAssetBlobUrl(path: string): Promise<string> {
  return (await loadAsset(path)).url
}

/** 取 url + 来源标注:useAssetBlob 需要 X-Attach-Source,与 url 同源缓存、同一次 fetch */
export async function getAssetDetail(path: string): Promise<{ url: string; source: string }> {
  const { url, source } = await loadAsset(path)
  return { url, source }
}

/** 清空缓存(全部 revoke)——测试用 */
export function dropAssetCache(): void {
  for (const entry of cache.values()) assetCacheDeps.revokeObjectURL(entry.url)
  cache.clear()
  totalBytes = 0
  inflight.clear()
}
