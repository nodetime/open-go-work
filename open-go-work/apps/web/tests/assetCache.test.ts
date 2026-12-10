/** assetCache.ts 用例:模块级 LRU 纯逻辑——命中零网络、命中提鲜改变淘汰顺序、
 *  50MB 上限逐最旧 revoke、淘汰后再 get 重新 fetch、dropAssetCache 清仓、
 *  并发去重(在途共享一次 fetch)、失败不缓存、X-Attach-Source 透传。
 *  依赖全部经 assetCacheDeps 注入假实现(node --test 无 DOM、无外网)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  assetCacheDeps,
  dropAssetCache,
  getAssetBlobUrl,
  getAssetDetail,
} from "../src/lib/assetCache.ts"

let seq = 0
let fetchLog: string[] = []
let revoked: string[] = []

/** 假响应:blob.size 用数字构造(兆),不占真内存;headers 只回 X-Attach-Source */
function fakeResponse(sizeMB: number, source = "") {
  return {
    ok: true,
    status: 200,
    blob: async () => ({ size: Math.round(sizeMB * 1024 * 1024) }),
    headers: { get: (name: string) => (name === "X-Attach-Source" ? source : null) },
  }
}

/** 每个用例开头重置:清缓存 + 换假依赖(sizes: path → 兆;sources: path → 来源标注) */
function reset(sizes: Record<string, number>, sources: Record<string, string> = {}) {
  dropAssetCache()
  fetchLog = []
  revoked = []
  seq = 0
  assetCacheDeps.getAdminKey = () => "test-key"
  assetCacheDeps.fetchAsset = (path) => {
    fetchLog.push(path)
    return Promise.resolve(fakeResponse(sizes[path] ?? 1, sources[path] ?? ""))
  }
  assetCacheDeps.createObjectURL = (blob) => `blob:fake-${++seq}(${blob.size})`
  assetCacheDeps.revokeObjectURL = (url) => {
    revoked.push(url)
  }
}

test("命中缓存:同 path 二次 get 零网络、url 复用、不 revoke", async () => {
  reset({ a: 1 })
  const u1 = await getAssetBlobUrl("a")
  const u2 = await getAssetBlobUrl("a")
  assert.equal(fetchLog.length, 1)
  assert.equal(u2, u1)
  assert.equal(revoked.length, 0)
})

test("LRU 顺序:命中提鲜——刚访问过的条目存活,未访问的按最旧顺序淘汰", async () => {
  reset({ a: 10, b: 10, c: 10, d: 40 })
  const ua = await getAssetBlobUrl("a")
  const ub = await getAssetBlobUrl("b")
  const uc = await getAssetBlobUrl("c") // 30MB ≤ 50MB 相安无事
  await getAssetBlobUrl("a") // 命中提鲜:顺序变为 b, c, a
  const ud = await getAssetBlobUrl("d") // +40 = 70MB → 逐最旧淘汰 b、c,剩 a+d=50MB
  assert.deepEqual(revoked, [ub, uc]) // 淘汰顺序 = 最旧优先
  assert.equal(revoked.includes(ua), false) // 刚访问过的 a 存活
  assert.equal(fetchLog.length, 4) // a/b/c/d 各发一次,a 第二次是命中零网络
  assert.notEqual(ud, ua)
})

test("50MB 上限:超额逐最旧 revoke;被淘汰后再 get 会重新 fetch", async () => {
  reset({ a: 30, b: 30 })
  const ua = await getAssetBlobUrl("a") // 30MB
  const ub = await getAssetBlobUrl("b") // +30 = 60MB > 50MB → a(最旧)被淘汰
  assert.deepEqual(revoked, [ua])
  const ua2 = await getAssetBlobUrl("a") // a 已淘汰 → 重新 fetch;插入后 b 又成最旧被淘汰
  assert.equal(fetchLog.length, 3) // a、b、a 重取共三次
  assert.deepEqual(revoked, [ua, ub])
  assert.notEqual(ua2, ua)
})

test("单条超 50MB:唯一条目不自我淘汰(调用方不会拿到已 revoke 的 url)", async () => {
  reset({ big: 60 })
  const u = await getAssetBlobUrl("big")
  assert.equal(revoked.length, 0)
  const u2 = await getAssetBlobUrl("big") // 命中,且未被淘汰
  assert.equal(u2, u)
  assert.equal(fetchLog.length, 1)
})

test("dropAssetCache:全部 revoke、缓存清空、再 get 重新 fetch", async () => {
  reset({ a: 1, b: 2 })
  const ua = await getAssetBlobUrl("a")
  const ub = await getAssetBlobUrl("b")
  dropAssetCache()
  assert.deepEqual(new Set(revoked), new Set([ua, ub]))
  const ua2 = await getAssetBlobUrl("a")
  assert.equal(fetchLog.length, 3) // a、b、drop 后 a 重取共三次
  assert.notEqual(ua2, ua)
})

test("并发去重:同 path 两个在途请求只 fetch 一次、结果共享", async () => {
  reset({})
  let release!: (r: ReturnType<typeof fakeResponse>) => void
  assetCacheDeps.fetchAsset = (path) => {
    fetchLog.push(path)
    return new Promise((res) => (release = res))
  }
  const p1 = getAssetBlobUrl("a")
  const p2 = getAssetBlobUrl("a") // p1 的 fetch 仍在途 → 共享同一 Promise
  release(fakeResponse(1))
  const [u1, u2] = await Promise.all([p1, p2])
  assert.equal(fetchLog.length, 1)
  assert.equal(u2, u1)
})

test("HTTP 失败不缓存:抛错且下次重试", async () => {
  reset({ a: 1 })
  let ok = false
  assetCacheDeps.fetchAsset = (path) => {
    fetchLog.push(path)
    return Promise.resolve({ ...fakeResponse(1), ok, status: ok ? 200 : 404 })
  }
  await assert.rejects(getAssetBlobUrl("a"), /HTTP 404/)
  ok = true
  await getAssetBlobUrl("a") // 失败未入缓存:重试成功
  assert.equal(fetchLog.length, 2)
})

test("网络异常不缓存不残留 inflight:两次都真发", async () => {
  reset({})
  assetCacheDeps.fetchAsset = (path) => {
    fetchLog.push(path)
    return Promise.reject(new Error("network down"))
  }
  await assert.rejects(getAssetBlobUrl("a"), /network down/)
  await assert.rejects(getAssetBlobUrl("a"), /network down/)
  assert.equal(fetchLog.length, 2)
})

test("X-Attach-Source 头透传:getAssetDetail 带出 source 且随缓存复用", async () => {
  reset({ a: 1 }, { a: "oss" })
  const d1 = await getAssetDetail("a")
  assert.equal(d1.source, "oss")
  const d2 = await getAssetDetail("a") // 命中,source 同源缓存
  assert.equal(d2.source, "oss")
  assert.equal(fetchLog.length, 1)
})
