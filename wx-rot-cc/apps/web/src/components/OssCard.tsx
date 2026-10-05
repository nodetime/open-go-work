import { Button } from "@/components/ui/button"
import { ossInstall, ossSave, ossStatus, ossTest, type OssStatus } from "@/lib/api"
import { cn } from "@/lib/utils"
import { CloudUpload, RefreshCw } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"

/** 设置页:OSS 能力闭环——检测/配置/测通路/测试链接(SaaS 化基建)。 */
export function OssCard() {
  const [st, setSt] = useState<OssStatus | null>(null)
  const [editing, setEditing] = useState(false)
  const [msg, setMsg] = useState("")
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState({ key: "", secret: "", bucket: "", endpoint: "" })

  const load = useCallback(
    () => ossStatus().then(setSt).catch((e: Error) => setMsg(e.message)), []
  )
  useEffect(() => { load() }, [load])

  const save = () => {
    setMsg("")
    ossSave({
      access_key_id: form.key, secret: form.secret,
      bucket: form.bucket, endpoint: form.endpoint,
    })
      .then(() => {
        setEditing(false)
        setMsg("已保存,正在测试通路…")
        setBusy(true)
        return ossTest()
      })
      .then(() => load())
      .catch((e: Error) => setMsg(e.message))
      .finally(() => setBusy(false))
  }

  const timer = useRef<number | null>(null)
  useEffect(() => () => { if (timer.current) window.clearInterval(timer.current) }, [])
  const install = () => {
    setMsg("")
    // 乐观置 installing:3s 轮询首拍回来前按钮即禁用,防快速双击触发 409
    setSt((s) => (s ? { ...s, installing: true } : s))
    ossInstall().then((r) => setMsg(r.msg)).catch((e: Error) => setMsg(e.message))
    if (!timer.current) {
      let fails = 0
      timer.current = window.setInterval(() => {
        ossStatus().then((cur) => {
          fails = 0
          setSt(cur)
          if (!cur.installing && timer.current) {
            window.clearInterval(timer.current)
            timer.current = null
          }
        }).catch(() => {
          // 连续 3 次拉不到状态:停止空转,提示用户手动刷新,
          // 不再无限 3s 轮询(服务不可达时尤其)
          if (++fails >= 3 && timer.current) {
            window.clearInterval(timer.current)
            timer.current = null
            setMsg("安装状态轮询失败,请稍后刷新页面查看")
          }
        })
      }, 3000)
    }
  }

  const test = () => {
    setMsg("")
    setBusy(true)
    ossTest()
      .then((r) => setMsg(r.ok ? "通路正常" : `测试失败:${r.detail}`))
      .catch((e: Error) => setMsg(e.message))
      .finally(() => { setBusy(false); load() })
  }

  const c = st?.config
  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-1.5 text-sm font-medium">
            <CloudUpload className="size-3.5" /> 分享存储(阿里云 OSS)
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            长文分享链接、早报详情页的底层通道
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button variant="ghost" size="sm" onClick={load} title="重新检测">
            <RefreshCw className="size-3.5" />
          </Button>
          {c?.configured && !editing && (
            <Button variant="outline" size="sm" disabled={busy} onClick={test}>
              测试通路
            </Button>
          )}
          {st && !(st.deps.cli && st.deps.oss2) && (
            <Button size="sm" disabled={st.installing} onClick={install}>
              {st.installing ? "安装中…" : "安装缺失依赖"}
            </Button>
          )}
        </div>
      </div>

      {c && !editing && (
        <div className="mt-2.5 grid grid-cols-[72px_1fr] gap-y-1 text-xs text-muted-foreground">
          <span>状态</span>
          <span className={c.configured ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600 dark:text-amber-400"}>
            {c.configured ? "已配置" : "未配置(分享能力降级为截断)"} · CLI {st.deps.cli ? "✓" : "缺失"}
          </span>
          <span>CLI 位置</span>
          <span className="break-all font-mono text-[11px] text-foreground/80">{st.deps.cli_path || "—"}</span>
          <span>oss2 版本</span>
          <span className="font-mono text-foreground/80">{st.deps.oss2 || "—"}</span>
          <span>AccessKey</span><span className="font-mono text-foreground/80">{c.key_id || "—"}</span>
          <span>Bucket</span><span className="font-mono text-foreground/80">{c.bucket || "—"}</span>
          <span>Endpoint</span><span className="font-mono text-foreground/80">{c.endpoint || "—"}</span>
          <span>配置来源</span>
          <span>{c.managed ? "控制台托管" : "预集成(保存后转为托管)"}</span>
        </div>
      )}

      {editing && (
        <div className="mt-2.5 space-y-2">
          {([
            ["key", "AccessKey ID", "LTAI…"],
            ["secret", "AccessKey Secret", "密钥(只进不回,保存后界面只见掩码)"],
            ["bucket", "Bucket 名", "如 nodetimetop"],
            ["endpoint", "Endpoint", "如 oss-cn-hongkong.aliyuncs.com"],
          ] as const).map(([k, label, ph]) => (
            <label key={k} className="block">
              <span className="text-[11px] text-muted-foreground">{label}</span>
              <input
                type={k === "secret" ? "password" : "text"}
                value={form[k]}
                onChange={(e) => setForm({ ...form, [k]: e.target.value })}
                placeholder={ph}
                className="mt-0.5 w-full rounded-md bg-background px-3 py-1.5 font-mono text-xs outline-none ring-1 ring-border focus:ring-2 focus:ring-ring"
              />
            </label>
          ))}
          <div className="flex gap-2">
            <Button size="sm" disabled={busy || Object.values(form).some((v) => !v)} onClick={save}>
              保存并测试
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setEditing(false)}>取消</Button>
          </div>
        </div>
      )}

      {!editing && !c?.configured && (
        <Button variant="outline" size="sm" className="mt-2.5" onClick={() => { if (c) setForm((f) => ({ ...f, bucket: c.bucket || f.bucket, endpoint: c.endpoint || f.endpoint })); setEditing(true) }}>
          填写配置
        </Button>
      )}
      {!editing && c?.configured && (
        <button className="mt-1.5 text-[11px] text-muted-foreground underline-offset-2 hover:underline" onClick={() => { if (c) setForm((f) => ({ ...f, bucket: c.bucket || f.bucket, endpoint: c.endpoint || f.endpoint })); setEditing(true) }}>
          修改配置
        </button>
      )}

      {st?.installing && (
        <p className="mt-2 animate-pulse text-xs text-muted-foreground">⏳ 安装中(pip 下载可达分钟级),完成自动刷新…</p>
      )}
      {st?.last_install && !st.installing && (
        <p className={cn("mt-1.5 text-[11px] leading-relaxed",
          st.last_install.ok ? "text-emerald-600 dark:text-emerald-400" : "text-destructive")}>
          上次安装 {st.last_install.at}:{st.last_install.ok ? "成功" : "失败"} · {st.last_install.detail}
        </p>
      )}
      {busy && <p className="mt-2 animate-pulse text-xs text-muted-foreground">⏳ 测试中(check + 上传探针)…</p>}
      {msg && !busy && <p className="mt-2 text-xs text-muted-foreground">{msg}</p>}
      {st?.last_test && (
        <p className={cn("mt-1.5 text-[11px] leading-relaxed",
          st.last_test.ok ? "text-emerald-600 dark:text-emerald-400" : "text-destructive")}>
          上次测试 {st.last_test.at}:{st.last_test.ok ? "通路正常" : "失败"}
          {st.last_test.ok && st.last_test.url && (
            <> · <a href={st.last_test.url} target="_blank" rel="noreferrer" className="underline underline-offset-2">点开测试链接验证</a></>
          )}
          {!st.last_test.ok && st.last_test.detail && `(${st.last_test.detail.slice(0, 80)})`}
        </p>
      )}
    </section>
  )
}
