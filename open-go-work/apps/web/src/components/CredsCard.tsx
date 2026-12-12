import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { getKey, NeedKeyError } from "@/lib/api"
import { cn } from "@/lib/utils"
import { ENV_SUGGESTIONS, finalizeEnvInput, normalizeEnvInput, validateEnvKey } from "@/lib/credEnv"
import {
  AUTH_LABEL,
  PROBE_PRESETS,
  emptyProbe,
  toProbePayload,
  validateProbeDraft,
  type ProbeAuth,
  type ProbeConfig,
  type ProbeMethod,
} from "@/lib/credProbe"
import { KeyRound, Pencil, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react"

/** 设置页 · 配置(定义时)首卡:凭证配置中心(ADR-005)。
 * 内置三件:测活(绿/红/黄三态)+ 粘贴即换;另可手动新建自定义凭证并删除。
 * 值只进不出(掩码展示)。 */

interface Cred {
  name: string
  label: string
  masked: string
  /** 手动新建的凭证:可删除,测活靠用户配置的地址;缺省(旧后端)按内置处理 */
  custom?: boolean
  /** 自定义凭证的环境变量名(即身份):系统里谁需要这个变量,就从这里取 */
  env_key?: string
  probe?: ProbeConfig | null
}

const LABEL_MAX = 30

type ProbeState = "ok" | "invalid" | "blocked" | "unset"

interface ProbeResult {
  state: ProbeState
  detail: string
}

const STATE_STYLE: Record<ProbeState, { dot: string; text: string; label: string }> = {
  ok: { dot: "bg-grow", text: "text-grow-ink", label: "有效" },
  invalid: { dot: "bg-red-500", text: "text-red-600 dark:text-red-400", label: "失效" },
  blocked: { dot: "bg-accent", text: "text-accent-foreground", label: "受限" },
  unset: { dot: "bg-muted-foreground/30", text: "text-muted-foreground", label: "未配置" },
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

export function CredsCard() {
  const [creds, setCreds] = useState<Cred[]>([])
  const [probes, setProbes] = useState<Record<string, ProbeResult>>({})
  const [testing, setTesting] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState("")
  const [msg, setMsg] = useState("")
  const [creating, setCreating] = useState(false)
  const [newLabel, setNewLabel] = useState("")
  const [newValue, setNewValue] = useState("")
  const [newEnvKey, setNewEnvKey] = useState("")
  const [newProbe, setNewProbe] = useState<ProbeConfig>(emptyProbe)
  const [createError, setCreateError] = useState("")
  const [probeEditing, setProbeEditing] = useState<string | null>(null)
  const [probeDraft, setProbeDraft] = useState<ProbeConfig>(emptyProbe)
  const [probeError, setProbeError] = useState("")

  const load = useCallback(() => {
    req<{ creds: Cred[] }>("/api/creds")
      .then((r) => setCreds(r.creds))
      .catch((e: Error) => setMsg(e.message))
  }, [])
  useEffect(load, [load])

  const test = async (name: string) => {
    setTesting(name)
    setMsg("")
    try {
      const r = await req<ProbeResult>(`/api/creds/${encodeURIComponent(name)}/test`, { method: "POST" })
      setProbes((p) => ({ ...p, [name]: r }))
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "测活失败")
    } finally {
      setTesting(null)
    }
  }

  const save = async (name: string) => {
    setMsg("")
    try {
      const r = await req<{ ok: boolean; msg: string }>(`/api/creds/${name}`, {
        method: "POST",
        body: JSON.stringify({ value: draft }),
      })
      setMsg(r.msg)
      setEditing(null)
      setDraft("")
      load()
      setProbes((p) => ({ ...p, [name]: { state: "unset", detail: "已更新,建议测活" } }))
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "保存失败")
    }
  }

  const create = async () => {
    setMsg("")
    const envKey = finalizeEnvInput(newEnvKey)
    const problem = validateEnvKey(envKey) || validateProbeDraft(newProbe)
    if (problem) {
      setCreateError(problem)
      return
    }
    setCreateError("")
    const probe = toProbePayload(newProbe)
    try {
      await req<{ ok: boolean; name: string }>("/api/creds", {
        method: "POST",
        body: JSON.stringify({
          label: newLabel.trim(),
          ...(envKey ? { env_key: envKey } : {}),
          value: newValue.trim(),
          ...(probe ? { probe } : {}),
        }),
      })
      setCreating(false)
      setNewLabel("")
      setNewEnvKey("")
      setNewValue("")
      setNewProbe(emptyProbe())
      setMsg("已创建")
      load()
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : "创建失败")
    }
  }

  const openProbeEditor = (c: Cred) => {
    if (probeEditing === c.name) {
      setProbeEditing(null)
      return
    }
    setProbeEditing(c.name)
    setProbeDraft(c.probe ?? emptyProbe())
    setProbeError("")
  }

  const saveProbe = async (name: string, clear: boolean) => {
    const problem = clear ? "" : validateProbeDraft(probeDraft)
    const payload = clear ? null : toProbePayload(probeDraft)
    if (problem || (!clear && !payload)) {
      setProbeError(problem || "请填写测试地址")
      return
    }
    setProbeError("")
    try {
      await req<{ ok: boolean }>(`/api/creds/${encodeURIComponent(name)}/probe`, {
        method: "PUT",
        body: JSON.stringify({ probe: payload }),
      })
      setProbeEditing(null)
      setProbes((p) => {
        const { [name]: _drop, ...rest } = p
        return rest
      })
      load()
    } catch (e) {
      setProbeError(e instanceof Error ? e.message : "保存失败")
    }
  }

  const remove = async (c: Cred) => {
    if (!window.confirm(`删除凭证「${c.label}」?值会从服务器上永久清除,依赖它的功能会失效。`)) return
    setMsg("")
    try {
      await req<{ ok: boolean }>(`/api/creds/${encodeURIComponent(c.name)}`, { method: "DELETE" })
      setMsg("已删除")
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "删除失败")
    }
  }

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center gap-2">
        <KeyRound className="size-4 text-primary" strokeWidth={1.75} />
        <div className="text-sm font-medium">凭证配置中心</div>
        <span className="text-[11px] text-muted-foreground">配置(定义时)· 值只进不出</span>
        <Button
          variant="outline"
          size="sm"
          className="ml-auto h-6 px-2 text-[11px]"
          aria-expanded={creating}
          onClick={() => setCreating((v) => !v)}
        >
          <Plus className="size-3" strokeWidth={2} />
          新建凭证
        </Button>
      </div>
      {creating && (
        <div className="mt-3 space-y-2 rounded-md border border-dashed border-border p-3">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="cred-new-label" className="w-16 shrink-0 text-xs text-muted-foreground">
              名称
            </label>
            <input
              id="cred-new-label"
              aria-label="凭证名称"
              maxLength={LABEL_MAX}
              className="h-7 min-w-0 flex-1 rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
              placeholder="如 Groq 语音识别 key"
              value={newLabel}
              onChange={(e) => setNewLabel(e.target.value)}
            />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="cred-new-env" className="w-16 shrink-0 text-xs text-muted-foreground">
              变量名
            </label>
            <input
              id="cred-new-env"
              aria-label="环境变量名"
              autoComplete="off"
              spellCheck={false}
              className="h-7 min-w-0 flex-1 rounded-md border border-input bg-card px-2 font-mono text-xs outline-none focus:border-primary/50"
              placeholder="留空则系统自动生成(CRED_ 开头),或自己填如 OGW_STT_API_KEY"
              value={newEnvKey}
              onChange={(e) => setNewEnvKey(normalizeEnvInput(e.target.value))}
            />
          </div>
          <div className="flex flex-wrap items-center gap-1.5 pl-[4.5rem]">
            <span className="text-[11px] text-muted-foreground">常用:</span>
            {ENV_SUGGESTIONS.map((sg) => (
              <Button key={sg.env_key} type="button" variant="outline" size="sm"
                className="h-6 px-2 font-mono text-[10.5px]" title={sg.hint}
                onClick={() => { setNewEnvKey(sg.env_key); setNewLabel((cur) => cur.trim() ? cur : sg.label) }}>
                {sg.env_key}
              </Button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="cred-new-value" className="w-16 shrink-0 text-xs text-muted-foreground">
              值
            </label>
            <input
              id="cred-new-value"
              aria-label="凭证值"
              type="password"
              autoComplete="off"
              className="h-7 min-w-0 flex-1 rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
              placeholder="粘贴密钥或令牌…"
              value={newValue}
              onChange={(e) => setNewValue(e.target.value)}
            />
            <Button
              size="sm"
              className="h-7 px-3 text-[11px]"
              disabled={!newLabel.trim() || !newValue.trim()}
              onClick={() => void create()}
            >
              创建
            </Button>
          </div>
          <details className="text-xs" open={Boolean(newProbe.url)}>
            <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
              测活设置(可选):填一个测试地址,之后就能一键验证这把凭证有没有失效
            </summary>
            <div className="mt-2">
              <ProbeFields value={newProbe} onChange={setNewProbe} />
            </div>
          </details>
          {createError && (
            <p role="alert" className="text-[11px] text-destructive">
              {createError}
            </p>
          )}
          <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">
            名称、环境变量名、值三者一体:环境变量名就是这条凭证的身份,系统里需要该变量的地方会从这里取(优先于进程环境变量)。保存后只显示掩码,存放在服务器 credentials.json(权限 0600)。
          </p>
        </div>
      )}
      <ul className="mt-3 space-y-2.5">
        {creds.map((c) => {
          const st = STATE_STYLE[probes[c.name]?.state ?? (c.masked ? "unset" : "unset")]
          return (
            <li key={c.name} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="w-32 shrink-0 text-muted-foreground">
                {c.label}
                {c.env_key && (
                  <span className="block truncate font-mono text-[10px] text-muted-foreground/60" title="环境变量名">
                    {c.env_key}
                  </span>
                )}
              </span>
              <span className="inline-block size-2 shrink-0 rounded-full" />
              <span className={cn("font-mono text-[11px]", c.masked ? "text-foreground/75" : "text-muted-foreground/50")}>
                {c.masked || "(未配置)"}
              </span>
              {probes[c.name] && (
                <span className={cn("flex items-center gap-1", st.text)}>
                  <span className={cn("inline-block size-1.5 rounded-full", st.dot)} />
                  {st.label}
                  <span className="text-muted-foreground/70">· {probes[c.name].detail}</span>
                </span>
              )}
              <span className="ml-auto flex items-center gap-1">
                {(!c.custom || c.probe) && (
                  <Button variant="outline" size="sm" className="h-6 px-2 text-[11px]"
                    disabled={testing === c.name || !c.masked}
                    onClick={() => void test(c.name)}>
                    {testing === c.name ? (
                      <RefreshCw className="size-3 animate-spin" strokeWidth={2} />
                    ) : (
                      <ShieldCheck className="size-3" strokeWidth={1.75} />
                    )}
                    测活
                  </Button>
                )}
                <Button variant="ghost" size="sm" className="h-6 px-2 text-[11px]"
                  onClick={() => { setEditing(editing === c.name ? null : c.name); setDraft("") }}>
                  <Pencil className="size-3" strokeWidth={1.75} />
                  {editing === c.name ? "收起" : "更换"}
                </Button>
                {c.custom && (
                  <Button variant="ghost" size="sm" className="h-6 px-2 text-[11px]"
                    onClick={() => openProbeEditor(c)}>
                    <ShieldCheck className="size-3" strokeWidth={1.75} />
                    测活设置
                  </Button>
                )}
                {c.custom && (
                  <Button variant="ghost" size="sm" className="h-6 px-2 text-[11px] text-destructive hover:text-destructive"
                    aria-label={`删除 ${c.label}`}
                    onClick={() => void remove(c)}>
                    <Trash2 className="size-3" strokeWidth={1.75} />
                    删除
                  </Button>
                )}
              </span>
              {probeEditing === c.name && (
                <div className="w-full space-y-2 rounded-md border border-dashed border-border p-3">
                  <ProbeFields value={probeDraft} onChange={setProbeDraft} />
                  {probeError && (
                    <p role="alert" className="text-[11px] text-destructive">
                      {probeError}
                    </p>
                  )}
                  <div className="flex justify-end gap-1.5">
                    {c.probe && (
                      <Button variant="ghost" size="sm" className="h-7 px-3 text-[11px]"
                        onClick={() => void saveProbe(c.name, true)}>
                        清除测活
                      </Button>
                    )}
                    <Button size="sm" className="h-7 px-3 text-[11px]"
                      onClick={() => void saveProbe(c.name, false)}>
                      保存测活设置
                    </Button>
                  </div>
                </div>
              )}
              {editing === c.name && (
                <div className="flex w-full items-center gap-1.5 pl-34">
                  <input
                    type="password"
                    className="h-7 flex-1 rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
                    placeholder={c.name === "oss_ak" ? "新 AK(保存后需再换 Secret)" : "粘贴新值…"}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                  />
                  <Button size="sm" className="h-7 px-3 text-[11px]" disabled={!draft.trim()} onClick={() => void save(c.name)}>
                    保存
                  </Button>
                </div>
              )}
            </li>
          )
        })}
        {!creds.length && <li className="text-xs text-muted-foreground">加载中…</li>}
      </ul>
      <p className="mt-2 text-[10.5px] leading-relaxed text-muted-foreground/70">
        智谱更换后同步 server .env,重启生效;OSS AK/Secret 成对保存后透写 oss-share;
        知乎 z_c0 已自动接管旧 cookie 文件。「受限」= 网络风控,凭证未必失效。
      </p>
      {msg && <p className="mt-1.5 text-xs text-muted-foreground">{msg}</p>}
    </section>
  )
}

/** 测活配置表单(新建面板与行内编辑共用):预设 + 地址 + 鉴权方式 + 方法。 */
function ProbeFields({ value, onChange }: { value: ProbeConfig; onChange: (v: ProbeConfig) => void }) {
  const set = (patch: Partial<ProbeConfig>) => onChange({ ...value, ...patch })
  const input = "h-7 min-w-0 flex-1 rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[11px] text-muted-foreground">常用预设:</span>
        {PROBE_PRESETS.map((p) => (
          <Button key={p.name} type="button" variant="outline" size="sm" className="h-6 px-2 text-[11px]"
            onClick={() => onChange({ ...p.probe })}>
            {p.name}
          </Button>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-16 shrink-0 text-xs text-muted-foreground">测试地址</span>
        <input aria-label="测试地址" className={cn(input, "font-mono")} placeholder="https://api.example.com/v1/models"
          value={value.url} onChange={(e) => set({ url: e.target.value })} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-16 shrink-0 text-xs text-muted-foreground">鉴权方式</span>
        <select aria-label="鉴权方式" className="h-7 rounded-md border border-input bg-card px-2 text-xs"
          value={value.auth} onChange={(e) => set({ auth: e.target.value as ProbeAuth })}>
          {(Object.keys(AUTH_LABEL) as ProbeAuth[]).map((k) => (
            <option key={k} value={k}>{AUTH_LABEL[k]}</option>
          ))}
        </select>
        {value.auth !== "bearer" && (
          <input aria-label="参数名" className={cn(input, "max-w-40 font-mono")} placeholder="名字,如 X-Api-Key"
            value={value.auth_name} onChange={(e) => set({ auth_name: e.target.value })} />
        )}
        <select aria-label="请求方法" className="h-7 rounded-md border border-input bg-card px-2 text-xs"
          value={value.method} onChange={(e) => set({ method: e.target.value as ProbeMethod })}>
          <option value="GET">GET</option>
          <option value="POST">POST</option>
        </select>
      </div>
      <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">
        测活会把凭证值发送到上面的地址,请只填可信的官方接口。仅支持 https,不允许内网/本机地址;
        2xx = 有效,401/403 = 失效,其他(网络、限流、跳转)= 受限。
      </p>
    </div>
  )
}
