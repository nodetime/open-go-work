/** 飞书接入卡片(设置 > 账号与通道):扫码创建机器人、连接状态、群内响应范围、解绑。
 *  桌面与手机共用同一份(纯响应式),逻辑在 lib/feishuModel,接口在 lib/feishuApi。 */
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { CredentialFields, type CredentialFieldSpec } from "@/components/im/CredentialFields"
import { GroupPolicyEditor } from "@/components/im/GroupPolicyEditor"
import { useRegistrationPolling } from "@/components/im/useRegistrationPolling"
import { Button } from "@/components/ui/button"
import {
  bindCredentials,
  cancelRegister,
  checkVoice,
  fetchFeishu,
  fetchRegisterStatus,
  savePolicy,
  startRegister,
  unbindFeishu,
  type FeishuInfo,
  type RegisterMode,
  type RegisterStatus,
  type VoiceCheck,
} from "@/lib/feishuApi"
import {
  connectionBadge,
  parseOpenIds,
  registerHint,
 
  shouldPoll,
  validateCredentials,
  validateTargetAppId,
  voiceStatus,
  sttEnvSnippet,
  STT_PROVIDERS,
  type GroupScope,
  type Tone,
} from "@/lib/feishuModel"
import { onHubChange } from "@/hooks/useHubSocket"
import { cn } from "@/lib/utils"

const CONNECTION_REFRESH_MS = 5000

const TONE_CLASS: Record<Tone, string> = {
  ok: "bg-primary/15 text-grow-ink",
  warn: "bg-accent/20 text-accent-foreground",
  bad: "bg-destructive/10 text-destructive",
  muted: "bg-muted text-muted-foreground",
}

const IDLE: RegisterStatus = { state: "idle", qr_url: null, qr_image: null, expires_in: null, error: "" }

const FEISHU_CREDENTIAL_FIELDS: readonly CredentialFieldSpec<"appId" | "appSecret" | "ownerOpenId">[] = [
  { id: "feishu-app-id", label: "App ID", key: "appId", placeholder: "cli_xxxxxxxxxxxxxxxx", secret: false },
  { id: "feishu-app-secret", label: "App Secret", key: "appSecret", placeholder: "", secret: true },
  { id: "feishu-owner", label: "所有者 open_id(可选)", key: "ownerOpenId", placeholder: "ou_xxxxxxxx", secret: false },
]

export function FeishuCard() {
  const [info, setInfo] = useState<FeishuInfo | null>(null)
  const [reg, setReg] = useState<RegisterStatus>(IDLE)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState("")
  const [draftError, setDraftError] = useState("")
  const [mode, setMode] = useState<RegisterMode>("create")
  const [existingOpen, setExistingOpen] = useState(false)
  const [targetAppId, setTargetAppId] = useState("")
  const [targetError, setTargetError] = useState("")
  const [voice, setVoice] = useState<VoiceCheck | null>(null)
  const [voiceBusy, setVoiceBusy] = useState(false)
  const [manualOpen, setManualOpen] = useState(false)
  const [cred, setCred] = useState({ appId: "", appSecret: "", ownerOpenId: "" })
  const [credError, setCredError] = useState("")
  const aliveRef = useRef(true)

  const reload = useCallback(async () => {
    try {
      const next = await fetchFeishu()
      if (!aliveRef.current) return
      setInfo(next)
      setDraft((prev) => (prev === "" ? next.allowlist.join("\n") : prev))
    } catch {
      /* 401 交全局 KeyGate;其他错误留旧状态,下次轮询再试 */
    }
  }, [])

  useEffect(() => {
    aliveRef.current = true
    void reload()
    const timer = window.setInterval(() => void reload(), CONNECTION_REFRESH_MS)
    const off = onHubChange(() => void reload())
    return () => {
      aliveRef.current = false
      window.clearInterval(timer)
      off()
    }
  }, [reload])

  // 扫码等待期:2s 轮询状态;绑定成功即刷新卡片
  useRegistrationPolling({
    state: reg.state,
    waiting: shouldPoll(reg.state),
    aliveRef,
    fetchStatus: fetchRegisterStatus,
    onUpdate: setReg,
    onBound: () => {
      toast.success("飞书机器人已创建并绑定")
      void reload()
    },
  })

  const begin = async (next: RegisterMode = mode) => {
    if (next === "existing") {
      const problem = validateTargetAppId(targetAppId)
      if (problem) {
        setTargetError(problem)
        return
      }
      setTargetError("")
    }
    setBusy(true)
    setMode(next)
    try {
      setReg(await startRegister(next, next === "existing" ? targetAppId.trim() || undefined : undefined))
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "发起接入失败")
    } finally {
      setBusy(false)
    }
  }

  const cancel = async () => {
    try {
      setReg(await cancelRegister())
    } catch {
      setReg(IDLE)
    }
  }

  const submitCredentials = async () => {
    const problem = validateCredentials(cred)
    if (problem) {
      setCredError(problem)
      return
    }
    setCredError("")
    setBusy(true)
    try {
      await bindCredentials({
        app_id: cred.appId.trim(),
        app_secret: cred.appSecret.trim(),
        owner_open_id: cred.ownerOpenId.trim(),
        brand: "feishu",
      })
      toast.success("已绑定飞书机器人")
      setCred({ appId: "", appSecret: "", ownerOpenId: "" })
      setManualOpen(false)
      await reload()
    } catch (e) {
      setCredError(e instanceof Error ? e.message : "绑定失败")
    } finally {
      setBusy(false)
    }
  }

  const runVoiceCheck = async () => {
    setVoiceBusy(true)
    try {
      setVoice(await checkVoice())
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "检测失败")
    } finally {
      setVoiceBusy(false)
    }
  }

  const changeScope = async (scope: GroupScope) => {
    if (!info) return
    try {
      setInfo(await savePolicy(scope, info.allowlist))
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "保存失败")
    }
  }

  const saveAllowlist = async () => {
    if (!info) return
    const { ids, invalid } = parseOpenIds(draft)
    if (invalid.length > 0) {
      setDraftError(`这些不像飞书 open_id(应以 ou_ 开头):${invalid.join("、")}`)
      return
    }
    setDraftError("")
    try {
      const next = await savePolicy(info.group_scope, ids)
      setInfo(next)
      setDraft(next.allowlist.join("\n"))
      toast.success("授权名单已保存")
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "保存失败")
    }
  }

  const unbind = async () => {
    if (!window.confirm("解绑飞书机器人?会断开连接并删除已保存的凭证;飞书里的应用本身不会被删除。")) return
    try {
      await unbindFeishu()
      setReg(IDLE)
      setDraft("")
      await reload()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "解绑失败")
    }
  }

  if (!info) return null
  const badge = connectionBadge(info.bound, info.connection, info.connection_error)

  return (
    <section className="rounded-lg border border-border bg-card p-4" aria-label="飞书通道">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium">飞书</span>
            <span className={cn("rounded-full px-2 py-0.5 text-[11px] font-medium", TONE_CLASS[badge.tone])}>
              {badge.label}
            </span>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {info.bound
              ? "把机器人拉进群并 @ 它,或直接私聊它,就能指挥数字员工。"
              : "扫码创建新机器人、选择已有机器人,或直接填写 App ID 与密钥;无需公网地址。"}
          </p>
        </div>
        {info.bound ? (
          <Button variant="outline" size="sm" onClick={() => void unbind()}>
            解绑
          </Button>
        ) : reg.state === "waiting" ? (
          <Button variant="outline" size="sm" onClick={() => void cancel()}>
            取消
          </Button>
        ) : (
          <div className="flex shrink-0 flex-wrap justify-end gap-2">
            <Button size="sm" disabled={busy} onClick={() => void begin("create")}>
              扫码创建新机器人
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              aria-expanded={existingOpen}
              onClick={() => setExistingOpen((v) => !v)}
            >
              选择已有机器人
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              aria-expanded={manualOpen}
              onClick={() => setManualOpen((v) => !v)}
            >
              手动填写凭证
            </Button>
          </div>
        )}
      </div>

      {!info.bound && reg.state !== "idle" && (
        <div className="mt-4 flex flex-col items-center gap-2 border-t border-dashed border-border pt-4">
          {reg.state === "waiting" && reg.qr_image && (
            <img
              src={reg.qr_image}
              alt="飞书扫码二维码"
              className="size-44 rounded-md border border-border bg-white p-2"
            />
          )}
          <p
            role="status"
            className={cn(
              "text-center text-xs",
              reg.state === "waiting" ? "text-muted-foreground" : "text-destructive",
            )}
          >
            {registerHint(reg)}
          </p>
          {reg.state !== "waiting" && (
            <Button size="sm" variant="outline" onClick={() => void begin()}>
              重新生成
            </Button>
          )}
        </div>
      )}

      {!info.bound && existingOpen && reg.state !== "waiting" && (
        <div className="mt-3 space-y-2 border-t border-dashed border-border pt-3">
          <label htmlFor="feishu-target-app" className="text-xs font-medium">
            要接入的机器人 App ID(可选)
          </label>
          <input
            id="feishu-target-app"
            value={targetAppId}
            placeholder="cli_xxxxxxxxxxxxxxxx"
            autoComplete="off"
            onChange={(e) => setTargetAppId(e.target.value)}
            className="h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[12px] outline-none focus:border-primary/50"
          />
          <p className="text-[11px] leading-relaxed text-muted-foreground">
            填了 App ID:二维码直接进入该机器人的确认页。不填:扫码后的页面标题仍是「创建飞书智能体应用」,
            请在页面里找「选择已有应用」入口。
          </p>
          {targetError && (
            <p role="alert" className="text-[11px] text-destructive">
              {targetError}
            </p>
          )}
          <div className="flex justify-end">
            <Button size="sm" disabled={busy} onClick={() => void begin("existing")}>
              生成二维码
            </Button>
          </div>
        </div>
      )}

      {!info.bound && reg.state !== "waiting" && (
        <div className={manualOpen ? "mt-3 border-t border-dashed border-border pt-3" : undefined}>
          {manualOpen && (
            <div className="space-y-2.5">
              <p className="text-[11px] leading-relaxed text-muted-foreground">
                在飞书开发者后台打开该应用的「凭证与基础信息」复制 App ID 和 App Secret。应用需已开启机器人能力,
                并在「事件与回调」里选「使用长连接接收事件」、订阅「接收消息」。
              </p>
              <CredentialFields
                fields={FEISHU_CREDENTIAL_FIELDS}
                values={cred}
                onChange={(key, value) => setCred((c) => ({ ...c, [key]: value }))}
              />
              {credError && (
                <p role="alert" className="text-[11px] text-destructive">
                  {credError}
                </p>
              )}
              <div className="flex justify-end">
                <Button size="sm" disabled={busy} onClick={() => void submitCredentials()}>
                  校验并绑定
                </Button>
              </div>
            </div>
          )}
        </div>
      )}

      {info.bound && (
        <div className="mt-4 space-y-4 border-t border-dashed border-border pt-4">
          <dl className="grid grid-cols-[72px_1fr] gap-y-1 text-xs">
            <dt className="text-muted-foreground">应用 ID</dt>
            <dd className="break-all font-mono text-foreground/80">{info.app_id}</dd>
            <dt className="text-muted-foreground">所有者</dt>
            <dd className="break-all font-mono text-foreground/80">{info.owner_open_id}</dd>
          </dl>

          <div className="rounded-md bg-muted/60 px-2.5 py-2">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-xs font-medium">语音识别</div>
                <p className="text-[11px] leading-relaxed text-muted-foreground">
                  飞书不提供现成转写;收到语音后机器人先转成文字再处理,并回显听到的内容。
                </p>
              </div>
              <Button size="sm" variant="outline" disabled={voiceBusy} onClick={() => void runVoiceCheck()}>
                {voiceBusy ? "检测中…" : "检测语音识别"}
              </Button>
            </div>
            {voice && <VoiceResult voice={voice} />}
          </div>

          <GroupPolicyEditor
            idPrefix="feishu"
            scope={info.group_scope}
            onScopeChange={(scope) => void changeScope(scope)}
            scopeHint={{
              everyone: "群里任何人 @ 机器人都会执行;未 @ 的群消息一律忽略。",
              allowlist: "只有所有者和下面名单里的人能下指令,其他人 @ 时机器人回复「无权限」。",
            }}
            allowlistLabel="授权成员 open_id(每行一个)"
            allowlistPlaceholder="ou_xxxxxxxxxxxx"
            allowlistFootnote="所有者始终有权限,无需重复添加"
            draft={draft}
            onDraftChange={setDraft}
            draftError={draftError}
            onSave={() => void saveAllowlist()}
          />
        </div>
      )}
    </section>
  )
}

function VoiceResult({ voice }: { voice: VoiceCheck }) {
  const status = voiceStatus(voice.state)
  return (
    <div className="mt-2 space-y-2 border-t border-dashed border-border pt-2" role="status">
      <span className={cn("inline-block rounded-full px-2 py-0.5 text-[11px] font-medium", TONE_CLASS[status.tone])}>
        {status.label}
      </span>
      {voice.hint && <p className="whitespace-pre-wrap text-[11px] leading-relaxed">{voice.hint}</p>}
      {voice.permission_url && (
        <a
          href={voice.permission_url}
          target="_blank"
          rel="noreferrer"
          className="block break-all text-[11px] text-primary underline-offset-2 hover:underline"
        >
          点此开通权限
        </a>
      )}
      {voice.detail && voice.state === "other" && (
        <p className="break-all font-mono text-[10.5px] text-muted-foreground">{voice.detail}</p>
      )}
      {status.needsSetup && (
        <details className="text-[11px]">
          <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
            改用第三方语音识别(推荐:在「凭证配置中心」新建下面三条同名凭证,保存即生效;也可写进服务端 .env 后重启)
          </summary>
          <div className="mt-1.5 space-y-2">
            {STT_PROVIDERS.map((p) => (
              <div key={p.name}>
                <div className="font-medium">
                  {p.name} <span className="font-normal text-muted-foreground">{p.note}</span>
                </div>
                <pre className="mt-0.5 overflow-x-auto rounded bg-background px-2 py-1.5 font-mono text-[10.5px]">
                  {sttEnvSnippet(p)}
                </pre>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  )
}
