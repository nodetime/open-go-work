/** 钉钉接入卡片(设置 > 账号与通道):扫码创建机器人、连接状态、群内响应范围、手动填凭证、解绑。
 *  桌面与手机共用同一份(纯响应式);逻辑在 lib/dingtalkModel,接口在 lib/dingtalkApi。 */
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { CredentialFields, type CredentialFieldSpec } from "@/components/im/CredentialFields"
import { GroupPolicyEditor } from "@/components/im/GroupPolicyEditor"
import { useRegistrationPolling } from "@/components/im/useRegistrationPolling"
import { Button } from "@/components/ui/button"
import {
  bindDingtalkCredentials,
  cancelDingtalkRegister,
  fetchDingtalk,
  fetchDingtalkRegisterStatus,
  saveDingtalkPolicy,
  startDingtalkRegister,
  unbindDingtalk,
  type DingtalkInfo,
  type DingtalkRegisterStatus,
} from "@/lib/dingtalkApi"
import {
  dingtalkRegisterHint,
  parseStaffIds,
  shouldPollDingtalk,
  validateDingtalkCredentials,
} from "@/lib/dingtalkModel"
import { connectionBadge, type GroupScope, type Tone } from "@/lib/feishuModel"
import { onHubChange } from "@/hooks/useHubSocket"
import { cn } from "@/lib/utils"

const CONNECTION_REFRESH_MS = 5000

const TONE_CLASS: Record<Tone, string> = {
  ok: "bg-primary/15 text-grow-ink",
  warn: "bg-accent/20 text-accent-foreground",
  bad: "bg-destructive/10 text-destructive",
  muted: "bg-muted text-muted-foreground",
}

const IDLE: DingtalkRegisterStatus = { state: "idle", qr_url: null, qr_image: null, expires_in: null, error: "" }

const DINGTALK_CREDENTIAL_FIELDS: readonly CredentialFieldSpec<"clientId" | "clientSecret">[] = [
  { id: "dingtalk-client-id", label: "Client ID", key: "clientId", placeholder: "dingxxxxxxxxxxxxxxxx", secret: false },
  { id: "dingtalk-client-secret", label: "Client Secret", key: "clientSecret", placeholder: "", secret: true },
]

export function DingtalkCard() {
  const [info, setInfo] = useState<DingtalkInfo | null>(null)
  const [reg, setReg] = useState<DingtalkRegisterStatus>(IDLE)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState("")
  const [draftError, setDraftError] = useState("")
  const [manualOpen, setManualOpen] = useState(false)
  const [cred, setCred] = useState({ clientId: "", clientSecret: "" })
  const [credError, setCredError] = useState("")
  const aliveRef = useRef(true)

  const reload = useCallback(async () => {
    try {
      const next = await fetchDingtalk()
      if (!aliveRef.current) return
      setInfo(next)
      setDraft((prev) => (prev === "" ? next.allowlist.join("\n") : prev))
    } catch {
      /* 401 交全局 KeyGate;其他错误留旧状态 */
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
    waiting: shouldPollDingtalk(reg.state),
    aliveRef,
    fetchStatus: fetchDingtalkRegisterStatus,
    onUpdate: setReg,
    onBound: () => {
      toast.success("钉钉机器人已创建并绑定")
      void reload()
    },
  })

  const begin = async () => {
    setBusy(true)
    try {
      setReg(await startDingtalkRegister())
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "发起接入失败")
    } finally {
      setBusy(false)
    }
  }

  const cancel = async () => {
    try {
      setReg(await cancelDingtalkRegister())
    } catch {
      setReg(IDLE)
    }
  }

  const changeScope = async (scope: GroupScope) => {
    if (!info) return
    try {
      setInfo(await saveDingtalkPolicy(scope, info.allowlist))
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "保存失败")
    }
  }

  const saveAllowlist = async () => {
    if (!info) return
    const { ids, invalid } = parseStaffIds(draft)
    if (invalid.length > 0) {
      setDraftError(`这些不是合法的成员 ID:${invalid.join("、")}`)
      return
    }
    setDraftError("")
    try {
      const next = await saveDingtalkPolicy(info.group_scope, ids)
      setInfo(next)
      setDraft(next.allowlist.join("\n"))
      toast.success("授权名单已保存")
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "保存失败")
    }
  }

  const submitCredentials = async () => {
    const problem = validateDingtalkCredentials(cred)
    if (problem) {
      setCredError(problem)
      return
    }
    setCredError("")
    setBusy(true)
    try {
      await bindDingtalkCredentials(cred.clientId.trim(), cred.clientSecret.trim())
      toast.success("已绑定钉钉机器人")
      setCred({ clientId: "", clientSecret: "" })
      setManualOpen(false)
      await reload()
    } catch (e) {
      setCredError(e instanceof Error ? e.message : "绑定失败")
    } finally {
      setBusy(false)
    }
  }

  const unbind = async () => {
    if (!window.confirm("解绑钉钉机器人?会断开连接并删除已保存的凭证;钉钉里的应用本身不会被删除。")) return
    try {
      await unbindDingtalk()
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
    <section className="rounded-lg border border-border bg-card p-4" aria-label="钉钉通道">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium">钉钉</span>
            <span className={cn("rounded-full px-2 py-0.5 text-[11px] font-medium", TONE_CLASS[badge.tone])}>
              {badge.label}
            </span>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {info.bound
              ? "把机器人拉进群并 @ 它,或直接私聊它,就能指挥数字员工。语音消息自带转写,无需额外配置。"
              : "扫码创建机器人,或直接填写已有应用的 Client ID 与密钥;无需公网地址。"}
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
            <Button size="sm" disabled={busy} onClick={() => void begin()}>
              扫码创建机器人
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
              alt="钉钉扫码二维码"
              className="size-44 rounded-md border border-border bg-white p-2"
            />
          )}
          <p
            role="status"
            className={cn(
              "max-w-md text-center text-xs",
              reg.state === "waiting" ? "text-muted-foreground" : "text-destructive",
            )}
          >
            {dingtalkRegisterHint(reg)}
          </p>
          {reg.state !== "waiting" && (
            <Button size="sm" variant="outline" onClick={() => void begin()}>
              重新生成
            </Button>
          )}
        </div>
      )}

      {!info.bound && reg.state !== "waiting" && (
        <div className={manualOpen ? "mt-3 border-t border-dashed border-border pt-3" : undefined}>
          {manualOpen && (
            <div className="space-y-2.5">
              <p className="text-[11px] leading-relaxed text-muted-foreground">
                在钉钉开发者后台打开该应用的「凭证与基础信息」复制 Client ID 和 Client Secret。应用需已开启机器人能力,
                并在「消息接收模式」里选「Stream 模式」。
              </p>
              <CredentialFields
                fields={DINGTALK_CREDENTIAL_FIELDS}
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
            <dt className="text-muted-foreground">Client ID</dt>
            <dd className="break-all font-mono text-foreground/80">{info.client_id}</dd>
          </dl>

          <GroupPolicyEditor
            idPrefix="dingtalk"
            scope={info.group_scope}
            onScopeChange={(scope) => void changeScope(scope)}
            scopeHint={{
              everyone: "群里任何人 @ 机器人都会执行(钉钉只会把 @ 机器人的群消息推过来)。",
              allowlist: "只有下面名单里的人能下指令,其他人发消息时机器人回复「无权限」,并附上对方的成员 ID。",
            }}
            allowlistLabel="授权成员 ID(每行一个)"
            allowlistPlaceholder="staffId,如 manager1234"
            allowlistFootnote="拿不到 ID?让对方先给机器人发一条消息,「无权限」回复里会带着他的 ID"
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
