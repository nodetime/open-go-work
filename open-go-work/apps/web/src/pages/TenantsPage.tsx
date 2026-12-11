/** 租户管理台(多租户 P0,超管视角):列表 + 详情抽屉(成员/plan/限额覆盖)。
 *  形状照 docs/multitenant-admin-prototype.html 原型;桌面表格/移动卡片
 *  同一份渲染(响应式),不做双版本。配额水位条在 P1 计量落地后接数据。 */
import { useCallback, useEffect, useState } from "react"
import { Building2, Plus, RefreshCw, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"
import {
  addMember,
  createOrg,
  patchOrg,
  fetchOrg,
  fetchOrgs,
  fetchPlans,
  removeMember,
  resetMemberPassword,
  setMemberRole,
  type OrgDetail,
  type OrgItem,
  type PlanItem,
} from "@/lib/orgsApi"

const PROVIDER_LABEL: Record<string, string> = {
  wechat: "微信", wework: "企微", feishu: "飞书", dingtalk: "钉钉", local: "本地",
}

function PlanBadge({ plan }: { plan: PlanItem | null }) {
  if (plan == null) return null
  const cls = plan.name === "ent" ? "bg-blue-50 text-blue-600"
    : plan.name === "pro" ? "bg-emerald-50 text-emerald-600"
    : "bg-muted text-muted-foreground"
  return (
    <span className={cn("rounded-full px-2 py-0.5 text-[11px] font-medium", cls)}>
      {plan.name === "free" ? "免费版" : plan.name === "pro" ? "专业版" : "企业版"}
    </span>
  )
}

function OrgDetailDrawer({ slug, plans, onClose, onChanged }: {
  slug: string
  plans: PlanItem[]
  onClose: () => void
  onChanged: () => void
}) {
  const [detail, setDetail] = useState<OrgDetail | null>(null)
  const [err, setErr] = useState("")
  const [msg, setMsg] = useState("")
  const [invUser, setInvUser] = useState("")
  const [invPass, setInvPass] = useState("")
  const [invRole, setInvRole] = useState("member")
  const [ovr, setOvr] = useState<Record<string, string>>({})

  const load = useCallback(() => {
    fetchOrg(slug).then((d) => {
      setDetail(d)
      setOvr({
        max_members: d.org.ovr.max_members?.toString() ?? "",
        max_projects: d.org.ovr.max_projects?.toString() ?? "",
        max_concurrent_turns: d.org.ovr.max_concurrent_turns?.toString() ?? "",
        monthly_tokens: d.org.ovr.monthly_tokens?.toString() ?? "",
      })
    }).catch((e) => setErr(e instanceof Error ? e.message : "读取失败"))
  }, [slug])
  useEffect(load, [load])

  async function savePlan(name: string) {
    try {
      await patchOrg(slug, { plan_name: name })
      load(); onChanged()
    } catch (e) { setErr(e instanceof Error ? e.message : "保存失败") }
  }

  async function saveOvr() {
    const body: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(ovr)) {
      body[`ovr_${k}`] = v.trim() === "" ? null : Number(v)
    }
    try {
      await patchOrg(slug, body)
      load(); onChanged()
    } catch (e) { setErr(e instanceof Error ? e.message : "保存失败") }
  }

  async function invite() {
    if (!invUser.trim() || !invPass.trim()) return
    try {
      await addMember(slug, {
        username: invUser.trim(), password: invPass.trim(), role: invRole })
      setInvUser(""); setInvPass("")
      load(); onChanged()
    } catch (e) { setErr(e instanceof Error ? e.message : "添加失败") }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/30" onClick={onClose}>
      <div
        className="anim-slide-in flex h-full w-full max-w-xl flex-col bg-background shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-border px-4 py-3">
          <Building2 className="size-4 text-primary/70" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium">{detail?.org.name ?? "…"}</p>
            <p className="truncate font-mono text-[11px] text-muted-foreground">
              orgs/{detail?.org.slug ?? slug}
              {detail?.org.is_personal ? " · 个人空间" : ""}
            </p>
          </div>
          {detail && <PlanBadge plan={detail.plan} />}
          <button onClick={onClose} className="rounded-md p-1.5 text-muted-foreground hover:bg-muted">
            <X className="size-4" />
          </button>
        </div>

        {err && <p className="px-4 pt-2 text-xs text-destructive">{err}</p>}
        {msg && <p className="px-4 pt-2 text-xs text-emerald-600">{msg}</p>}
        {!detail ? (
          <p className="p-4 text-sm text-muted-foreground">载入中…</p>
        ) : (
          <div className="flex-1 space-y-6 overflow-y-auto p-4">
            {/* 订阅计划 */}
            <section>
              <h3 className="mb-2 text-[13px] font-semibold">订阅计划</h3>
              <div className="grid grid-cols-3 gap-2 max-sm:grid-cols-1">
                {plans.map((p) => (
                  <button
                    key={p.name}
                    onClick={() => void savePlan(p.name)}
                    className={cn(
                      "rounded-xl border p-3 text-left transition-colors",
                      detail.plan?.name === p.name
                        ? "border-primary bg-primary/5"
                        : "border-border hover:border-border-foreground/30")}
                  >
                    <p className="text-[13px] font-semibold">
                      {p.name === "free" ? "免费版" : p.name === "pro" ? "专业版" : "企业版"}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {p.price_monthly ? `¥${p.price_monthly}/月` : "按需"}
                    </p>
                    <ul className="mt-1.5 space-y-0.5 text-[11px] text-muted-foreground">
                      <li>{p.max_projects >= 99 ? "项目不限" : `${p.max_projects} 项目`} · {p.max_members >= 99 ? "成员不限" : `${p.max_members} 成员`}</li>
                      <li>并发 {p.max_concurrent_turns} 轮 · 月 {(p.monthly_token_quota / 10000).toFixed(p.monthly_token_quota % 10000 ? 1 : 0)}亿 token</li>
                    </ul>
                  </button>
                ))}
              </div>
            </section>

            {/* 限额覆盖 */}
            <section>
              <h3 className="mb-2 text-[13px] font-semibold">
                限额覆盖 <span className="font-normal text-muted-foreground">(留空=用 plan 默认)</span>
              </h3>
              <div className="grid grid-cols-2 gap-2 max-sm:grid-cols-1">
                {([
                  ["max_members", "成员席位"],
                  ["max_projects", "项目数"],
                  ["max_concurrent_turns", "并发轮"],
                  ["monthly_tokens", "月 token(万)"],
                ] as const).map(([k, label]) => (
                  <label key={k} className="flex items-center gap-2 rounded-lg border border-border px-3 py-2">
                    <span className="w-24 shrink-0 text-xs text-muted-foreground">{label}</span>
                    <Input
                      value={ovr[k] ?? ""}
                      onChange={(e) => setOvr({ ...ovr, [k]: e.target.value })}
                      placeholder="默认"
                      inputMode="numeric"
                      className="h-7 text-xs"
                    />
                  </label>
                ))}
              </div>
              <Button size="sm" className="mt-2" onClick={() => void saveOvr()}>保存覆盖</Button>
            </section>

            {/* 成员 */}
            <section>
              <h3 className="mb-2 text-[13px] font-semibold">
                成员 <span className="font-normal text-muted-foreground">({detail.members.length})</span>
              </h3>
              <div className="overflow-hidden rounded-lg border border-border">
                {detail.members.map((m, i) => (
                  <div
                    key={m.user_id}
                    className={cn(
                      "flex flex-wrap items-center gap-2 px-3 py-2 text-[13px]",
                      i > 0 && "border-t border-border")}
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium">
                        {m.display_name || m.username}
                        {m.is_superadmin && (
                          <span className="ml-1.5 rounded-full bg-primary/10 px-2 py-0.5 text-[10px] text-primary">
                            平台管理员
                          </span>
                        )}
                      </p>
                      <p className="truncate font-mono text-[11px] text-muted-foreground">
                        {m.username}
                        {m.providers.length > 0 && ` · ${m.providers.map((p) => PROVIDER_LABEL[p] ?? p).join("/")}`}
                      </p>
                    </div>
                    {m.role === "owner" && (
                      <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-600">所有者</span>
                    )}
                    {m.role !== "owner" && (
                      <select
                        value={m.role}
                        onChange={(e) => {
                          void setMemberRole(slug, m.user_id, e.target.value)
                            .then(load).catch((x) => setErr(x.message))
                        }}
                        className="rounded-md border border-border bg-transparent px-1.5 py-1 text-xs"
                      >
                        <option value="admin">管理员</option>
                        <option value="member">成员</option>
                      </select>
                    )}
                    <button
                      onClick={() => void resetMemberPassword(slug, m.user_id)
                        .then((r) => {
                          setErr("")
                          setMsg(`已重置 ${m.username} 的密码为 ${r.password}`)
                        })
                        .catch((x) => { setMsg(""); setErr(x.message) })}
                      className="text-xs text-muted-foreground hover:text-foreground"
                      title="重置为默认密码 123456"
                    >
                      重置密码
                    </button>
                    {m.role !== "owner" && (
                      <button
                        onClick={() => void removeMember(slug, m.user_id)
                          .then(load).catch((x) => setErr(x.message))}
                        className="text-xs text-muted-foreground hover:text-destructive"
                      >
                        移除
                      </button>
                    )}
                  </div>
                ))}
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                <Input value={invUser} onChange={(e) => setInvUser(e.target.value)}
                  placeholder="用户名(已有则直接入组)" className="h-8 w-44 text-xs" />
                <Input value={invPass} onChange={(e) => setInvPass(e.target.value)}
                  placeholder="初始密码(新账号)" type="password" className="h-8 w-36 text-xs" />
                <select value={invRole} onChange={(e) => setInvRole(e.target.value)}
                  className="h-8 rounded-md border border-border bg-transparent px-2 text-xs">
                  <option value="member">成员</option>
                  <option value="admin">管理员</option>
                </select>
                <Button size="sm" variant="outline" onClick={() => void invite()}>添加</Button>
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  )
}

export function TenantsPage({ embedded = false }: { embedded?: boolean }) {
  const [orgs, setOrgs] = useState<OrgItem[]>([])
  const [plans, setPlans] = useState<PlanItem[]>([])
  const [err, setErr] = useState("")
  const [openSlug, setOpenSlug] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState("")

  const load = useCallback(() => {
    fetchOrgs().then((r) => setOrgs(r.orgs)).catch((e) =>
      setErr(e instanceof Error ? e.message : "读取失败"))
  }, [])
  useEffect(() => {
    load()
    fetchPlans().then((r) => setPlans(r.plans)).catch(() => {})
  }, [load])

  const planOf = (id: number | null) => plans.find((p) => p.id === id) ?? null

  // IA 八:作为「管理与设置」的租户二级页嵌入(embedded)——分区页头已给
  // 标题与说明,这里不再自带标题行与页面外壳,只留计数与操作钮
  return (
    <div className={embedded ? "w-full" : "mx-auto w-full max-w-4xl px-4 py-4"}>
      <div className="mb-3 flex items-center gap-2">
        {!embedded && <h1 className="text-base font-semibold">租户管理</h1>}
        <span className="text-xs text-muted-foreground">{orgs.length} 个租户</span>
        <div className="ml-auto flex gap-2">
          <Button size="sm" variant="outline" onClick={load}>
            <RefreshCw className="mr-1 size-3.5" /> 刷新
          </Button>
          <Button size="sm" onClick={() => setCreating(true)}>
            <Plus className="mr-1 size-3.5" /> 新建租户
          </Button>
        </div>
      </div>

      {creating && (
        <div className="mb-3 flex gap-2 rounded-lg border border-border bg-card p-2">
          <Input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="租户名称(如:深蓝科技)"
            className="h-8 text-xs"
            onKeyDown={(e) => {
              if (e.key !== "Enter" || !newName.trim()) return
              void createOrg({ name: newName.trim() }).then(() => {
                setCreating(false); setNewName(""); load()
              }).catch((x) => setErr(x.message))
            }}
          />
          <Button size="sm" onClick={() => {
            if (!newName.trim()) return
            void createOrg({ name: newName.trim() }).then(() => {
              setCreating(false); setNewName(""); load()
            }).catch((x) => setErr(x.message))
          }}>创建</Button>
          <Button size="sm" variant="ghost" onClick={() => setCreating(false)}>取消</Button>
        </div>
      )}

      {err && <p className="pb-2 text-xs text-destructive">{err}</p>}

      {/* 桌面表格 / 移动卡片:同一数据两副皮 */}
      <div className="overflow-hidden rounded-xl border border-border bg-card max-md:hidden">
        <table className="w-full text-[13px]">
          <thead>
            <tr className="border-b border-border text-left text-xs text-muted-foreground">
              <th className="px-4 py-2 font-medium">租户</th>
              <th className="px-4 py-2 font-medium">Plan</th>
              <th className="px-4 py-2 font-medium">成员 / 项目</th>
              <th className="px-4 py-2 font-medium">状态</th>
            </tr>
          </thead>
          <tbody>
            {orgs.map((o) => (
              <tr
                key={o.id}
                onClick={() => setOpenSlug(o.slug)}
                className="cursor-pointer border-b border-border last:border-none hover:bg-muted/40"
              >
                <td className="px-4 py-2.5">
                  <p className="font-medium">
                    {o.name}
                    {o.is_personal && <span className="ml-1.5 text-[11px] text-muted-foreground">个人空间</span>}
                  </p>
                  <p className="font-mono text-[11px] text-muted-foreground">{o.slug}</p>
                </td>
                <td className="px-4 py-2.5"><PlanBadge plan={planOf(o.plan_id)} /></td>
                <td className="px-4 py-2.5 tabular-nums">{o.members} / {o.projects}</td>
                <td className="px-4 py-2.5">
                  <span className={o.enabled ? "text-emerald-600" : "text-muted-foreground"}>
                    {o.enabled ? "● 启用" : "○ 停用"}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="space-y-2 md:hidden">
        {orgs.map((o) => (
          <button
            key={o.id}
            onClick={() => setOpenSlug(o.slug)}
            className="flex w-full items-center gap-2 rounded-xl border border-border bg-card px-3 py-2.5 text-left"
          >
            <div className="min-w-0 flex-1">
              <p className="text-[13px] font-medium">
                {o.name}
                {o.is_personal && <span className="ml-1 text-[11px] text-muted-foreground">个人</span>}
              </p>
              <p className="truncate font-mono text-[11px] text-muted-foreground">
                {o.slug} · {o.members}成员/{o.projects}项目
              </p>
            </div>
            <PlanBadge plan={planOf(o.plan_id)} />
          </button>
        ))}
      </div>

      {openSlug && (
        <OrgDetailDrawer
          slug={openSlug}
          plans={plans}
          onClose={() => setOpenSlug(null)}
          onChanged={load}
        />
      )}
    </div>
  )
}
