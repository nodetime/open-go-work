/** 一键接入的表单:三组——这台机器 / SSH 连接 / 远端设置。只负责呈现与输入,
 *  校验结果、提交、聚焦哪个字段由 OneClickEnroll 决定。 */
import { useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react"
import { ChevronDown, Eye, EyeOff, FileUp } from "lucide-react"
import { isLoopbackServerUrl, type EnrollField, type EnrollFieldErrors, type EnrollForm } from "@/lib/enrollJob"
import { privateKeyHint, type KeyHintTone } from "@/lib/enrollView"
import { KIND_LABEL } from "@/lib/machines"
import { cn } from "@/lib/utils"
import { FieldMessage, FormField, INPUT_CLASS, Notice, Segmented } from "./enrollKit"

/** 私钥文件不会超过几 KB;再大基本是选错了文件,不往输入框里塞 */
const MAX_KEY_FILE_BYTES = 64 * 1024

const LABEL_OPTIONS = [
  { value: "local", label: KIND_LABEL.local },
  { value: "remote", label: KIND_LABEL.remote },
] as const

const AUTH_OPTIONS = [
  { value: "password", label: "密码" },
  { value: "key", label: "私钥" },
] as const

const KEY_HINT_CLASS: Record<KeyHintTone, string> = {
  ok: "text-grow-ink",
  warn: "text-accent-foreground",
  bad: "text-destructive",
}

export interface OneClickFormProps {
  formId: string
  form: EnrollForm
  errors: EnrollFieldErrors
  /** 各字段的 DOM id,父组件按它聚焦第一个出错的字段 */
  fieldId: (field: EnrollField | "workDir" | "keyPath" | "passphrase") => string
  serverUrlOpen: boolean
  onToggleServerUrl: () => void
  nameRef: RefObject<HTMLInputElement | null>
  onPatch: (changes: Partial<EnrollForm>) => void
  onSubmit: () => void
}

function describedBy(id: string, error: string | undefined, hasHint: boolean): string | undefined {
  if (error) return `${id}-error`
  return hasHint ? `${id}-hint` : undefined
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3.5">
      <h3 className="text-[12px] font-semibold text-grow-ink">{title}</h3>
      {children}
    </section>
  )
}

export function OneClickForm({
  formId,
  form,
  errors,
  fieldId,
  serverUrlOpen,
  onToggleServerUrl,
  nameRef,
  onPatch,
  onSubmit,
}: OneClickFormProps) {
  const [passwordVisible, setPasswordVisible] = useState(false)
  const [keyFileError, setKeyFileError] = useState("")
  const fileRef = useRef<HTMLInputElement>(null)
  const keyHint = privateKeyHint(form.privateKey)
  const loopback = isLoopbackServerUrl(form.serverUrl)
  const addressError = [errors.user, errors.host, errors.port].filter(Boolean).join(";") || undefined
  const addressMessageId = fieldId("host")

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    onSubmit()
  }

  async function readKeyFile(file: File | undefined) {
    if (!file) return
    if (file.size > MAX_KEY_FILE_BYTES) {
      setKeyFileError(`${file.name} 有 ${Math.ceil(file.size / 1024)} KB,不像私钥文件`)
      return
    }
    try {
      onPatch({ privateKey: await file.text() })
      setKeyFileError("")
    } catch (e) {
      setKeyFileError(`读取 ${file.name} 失败:${e instanceof Error ? e.message : String(e)}`)
    }
  }

  return (
    <form id={formId} noValidate onSubmit={handleSubmit} className="anim-fade space-y-6 pt-1">
      <Group title="这台机器">
        <FormField id={fieldId("name")} label="名称" required error={errors.name} hint="列表和项目归属里显示的就是它,全局唯一">
          <input
            ref={nameRef}
            id={fieldId("name")}
            className={cn(INPUT_CLASS, "font-mono")}
            placeholder="如 ali-prod"
            autoComplete="off"
            spellCheck={false}
            aria-required
            aria-invalid={errors.name ? true : undefined}
            aria-describedby={describedBy(fieldId("name"), errors.name, true)}
            value={form.name}
            onChange={(e) => onPatch({ name: e.target.value })}
          />
        </FormField>
        <div className="space-y-1.5">
          <p className="text-[12.5px] font-medium text-foreground/90">类别</p>
          <Segmented name={`${formId}-label`} legend="机器类别" value={form.label} options={LABEL_OPTIONS} onChange={(label) => onPatch({ label })} />
          <p className="text-[11.5px] text-muted-foreground">本机是和你同一网络的个人电脑,远端是云主机或托管机器;仅作标签,可事后修改</p>
        </div>
      </Group>

      <Group title="SSH 连接">
        <div className="space-y-1.5">
          <label htmlFor={fieldId("host")} className="text-[12.5px] font-medium text-foreground/90">
            SSH 地址<span aria-hidden className="ml-0.5 text-destructive/80">*</span>
            <span className="sr-only">(必填)</span>
          </label>
          {/* 用户名@主机:端口 合成一行:与机器列表副标题的写法一致,用户一眼认得 */}
          <div
            className={cn(
              "flex h-10 items-stretch overflow-hidden rounded-md border border-input bg-background font-mono text-[13px] sm:h-9",
              "transition-[border-color,box-shadow] duration-150 focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/25",
              addressError && "border-destructive/70 focus-within:ring-destructive/15",
            )}
          >
            <input
              id={fieldId("user")}
              aria-label="用户名"
              aria-required
              aria-invalid={errors.user ? true : undefined}
              aria-describedby={addressError ? `${addressMessageId}-error` : undefined}
              autoComplete="off"
              spellCheck={false}
              autoCapitalize="off"
              // field-sizing 让用户名框随内容收放,「root@」贴在一起读;不支持的浏览器退回固定宽度
              className="w-[4.75rem] min-w-[3.5rem] max-w-[9rem] supports-[field-sizing:content]:w-auto bg-transparent pl-3 pr-1 outline-none [field-sizing:content] aria-[invalid=true]:bg-destructive/[0.06]"
              value={form.user}
              onChange={(e) => onPatch({ user: e.target.value })}
            />
            <span aria-hidden className="flex items-center text-muted-foreground/70">
              @
            </span>
            <input
              id={fieldId("host")}
              aria-label="主机地址"
              aria-required
              aria-invalid={errors.host ? true : undefined}
              aria-describedby={addressError ? `${addressMessageId}-error` : `${addressMessageId}-hint`}
              autoComplete="off"
              spellCheck={false}
              autoCapitalize="off"
              inputMode="url"
              placeholder="203.0.113.9"
              className="min-w-0 flex-1 bg-transparent px-1.5 outline-none placeholder:text-muted-foreground/55 aria-[invalid=true]:bg-destructive/[0.06]"
              value={form.host}
              onChange={(e) => onPatch({ host: e.target.value })}
            />
            <span aria-hidden className="flex items-center text-muted-foreground/70">
              :
            </span>
            <input
              id={fieldId("port")}
              aria-label="端口"
              aria-invalid={errors.port ? true : undefined}
              aria-describedby={addressError ? `${addressMessageId}-error` : undefined}
              inputMode="numeric"
              placeholder="22"
              className="w-14 min-w-0 bg-transparent pl-1.5 pr-3 tabular-nums outline-none placeholder:text-muted-foreground/55 aria-[invalid=true]:bg-destructive/[0.06]"
              value={form.port}
              onChange={(e) => onPatch({ port: e.target.value })}
            />
          </div>
          <FieldMessage id={addressMessageId} error={addressError} hint="用户名 @ 主机 : 端口,端口留空按 22" />
        </div>

        <div className="space-y-2">
          <p className="text-[12.5px] font-medium text-foreground/90">认证方式</p>
          <Segmented
            name={`${formId}-auth`}
            legend="认证方式"
            value={form.authMethod}
            options={AUTH_OPTIONS}
            onChange={(authMethod) => onPatch({ authMethod })}
          />
        </div>

        {/* 切换认证方式不清空另一边已填的内容:来回切是常见的犹豫,不该让人重输;请求体只带当前方式(buildEnrollJobBody 保证) */}
        {form.authMethod === "password" ? (
          <FormField id={fieldId("password")} label="密码" required error={errors.password}>
            <div className="relative">
              <input
                id={fieldId("password")}
                type={passwordVisible ? "text" : "password"}
                autoComplete="off"
                aria-required
                aria-invalid={errors.password ? true : undefined}
                aria-describedby={describedBy(fieldId("password"), errors.password, false)}
                className={cn(INPUT_CLASS, "pr-11")}
                placeholder="SSH 登录密码"
                value={form.password}
                onChange={(e) => onPatch({ password: e.target.value })}
              />
              <button
                type="button"
                aria-label={passwordVisible ? "隐藏密码" : "显示密码"}
                aria-pressed={passwordVisible}
                onClick={() => setPasswordVisible((visible) => !visible)}
                className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35"
              >
                {passwordVisible ? <EyeOff aria-hidden className="size-4" /> : <Eye aria-hidden className="size-4" />}
              </button>
            </div>
          </FormField>
        ) : (
          <div className="anim-fade space-y-3.5">
            <FormField
              id={fieldId("privateKey")}
              label="私钥"
              required
              error={errors.privateKey ?? (keyFileError || undefined)}
              aside={
                <button
                  type="button"
                  onClick={() => fileRef.current?.click()}
                  className="-mr-1 flex h-8 items-center gap-1 rounded-md px-1.5 text-[12px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35"
                >
                  <FileUp aria-hidden className="size-3.5" />
                  从文件读取
                </button>
              }
              hint={
                keyHint ? (
                  <span aria-live="polite" className={KEY_HINT_CLASS[keyHint.tone]}>
                    {keyHint.text}
                  </span>
                ) : (
                  "粘贴私钥全文;内容只随这次请求发出,不会保存"
                )
              }
            >
              <textarea
                id={fieldId("privateKey")}
                rows={4}
                spellCheck={false}
                autoCapitalize="off"
                autoCorrect="off"
                aria-invalid={errors.privateKey ? true : undefined}
                aria-describedby={describedBy(fieldId("privateKey"), errors.privateKey ?? keyFileError, true)}
                className={cn(INPUT_CLASS, "h-auto min-h-24 resize-y py-2 font-mono text-[11.5px] leading-relaxed sm:h-auto")}
                placeholder={"-----BEGIN OPENSSH PRIVATE KEY-----\n…\n-----END OPENSSH PRIVATE KEY-----"}
                value={form.privateKey}
                onChange={(e) => onPatch({ privateKey: e.target.value })}
              />
              <input
                ref={fileRef}
                type="file"
                tabIndex={-1}
                aria-hidden
                className="hidden"
                onChange={(e) => {
                  void readKeyFile(e.target.files?.[0])
                  // 清空选择,同一个文件改过后还能再选一次
                  e.target.value = ""
                }}
              />
            </FormField>
            <FormField id={fieldId("keyPath")} label="或:控制面机器上的私钥路径" hint="私钥已放在控制面服务器上时填这里,两者填一个即可">
              <input
                id={fieldId("keyPath")}
                className={cn(INPUT_CLASS, "font-mono")}
                placeholder="/root/.ssh/id_ed25519"
                spellCheck={false}
                autoCapitalize="off"
                aria-describedby={`${fieldId("keyPath")}-hint`}
                value={form.keyPath}
                onChange={(e) => onPatch({ keyPath: e.target.value })}
              />
            </FormField>
            <FormField id={fieldId("passphrase")} label="私钥口令" hint="私钥没设口令就留空">
              <input
                id={fieldId("passphrase")}
                type="password"
                autoComplete="off"
                className={INPUT_CLASS}
                aria-describedby={`${fieldId("passphrase")}-hint`}
                value={form.passphrase}
                onChange={(e) => onPatch({ passphrase: e.target.value })}
              />
            </FormField>
          </div>
        )}
      </Group>

      <Group title="远端设置">
        <FormField id={fieldId("workDir")} label="工作目录" hint="远端项目放在这里;留空用 ~/workspace,不存在会自动创建">
          <input
            id={fieldId("workDir")}
            className={cn(INPUT_CLASS, "font-mono")}
            placeholder="~/workspace"
            spellCheck={false}
            autoCapitalize="off"
            aria-describedby={`${fieldId("workDir")}-hint`}
            value={form.workDir}
            onChange={(e) => onPatch({ workDir: e.target.value })}
          />
        </FormField>

        <div className="space-y-2">
          {/* 折叠时也露出当前值:多数人不用改,但应该看得见它是什么 */}
          <button
            type="button"
            aria-expanded={serverUrlOpen}
            aria-controls={`${fieldId("serverUrl")}-panel`}
            onClick={onToggleServerUrl}
            className="group -mx-1.5 flex min-h-10 w-[calc(100%+0.75rem)] items-center gap-2 rounded-md px-1.5 text-left transition-colors hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35 sm:min-h-9"
          >
            <ChevronDown
              aria-hidden
              className={cn("size-3.5 shrink-0 text-muted-foreground transition-transform duration-200 motion-reduce:transition-none", !serverUrlOpen && "-rotate-90")}
            />
            <span className="shrink-0 text-[12.5px] font-medium text-foreground/90">回连地址</span>
            {!serverUrlOpen && <span className="min-w-0 truncate font-mono text-[12px] text-muted-foreground">{form.serverUrl}</span>}
            {loopback && (
              <span className="ml-auto shrink-0 rounded-full bg-accent/20 px-2 py-0.5 text-[11px] font-medium text-accent-foreground">需要修改</span>
            )}
          </button>
          {serverUrlOpen && (
            <div id={`${fieldId("serverUrl")}-panel`} className="anim-fade space-y-2">
              <input
                id={fieldId("serverUrl")}
                className={cn(INPUT_CLASS, "font-mono")}
                inputMode="url"
                spellCheck={false}
                autoCapitalize="off"
                aria-label="回连地址"
                aria-invalid={errors.serverUrl ? true : undefined}
                aria-describedby={describedBy(fieldId("serverUrl"), errors.serverUrl, true)}
                value={form.serverUrl}
                onChange={(e) => onPatch({ serverUrl: e.target.value })}
              />
              <FieldMessage id={fieldId("serverUrl")} error={errors.serverUrl} hint="远端机器接入后用这个地址访问控制面,缺省是你现在打开的站点地址" />
            </div>
          )}
          {loopback && (
            <Notice tone="warn">这是回环地址,远端机器访问不到它。请改成远端能访问到的控制面地址,例如服务器的公网域名或内网 IP。</Notice>
          )}
        </div>
      </Group>
      {/* 提交按钮在对话框底栏,经 form 属性关联到本表单,输入框里按 Enter 照样提交 */}
    </form>
  )
}
