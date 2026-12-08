/** 协议 × 模型 ID 输入(桌面/移动两版模型表单共用,2026-12-09)。
 *
 *  纯组件:不含状态,值与变更全由 props 进出。拼接/反解逻辑在 lib/modelProtocol
 *  (纯函数,可单测);表单状态机在 ./shared 的 useModelForm。
 *
 *  此前是一个整串输入框(litellm_model),用户要自己手敲 "anthropic/" 这类前缀,
 *  前缀到底是协议还是名字的一部分说不清。现在拆成:协议下拉(三项,互斥)+ 模型 ID,
 *  并实时显示「将保存为 …」让用户看到最终存进网关的整串。 */
import { PROTOCOLS, joinModel, protocolOf, splitModel, type ModelProtocol } from "@/lib/modelProtocol"

export function ProtocolModelFields({
  protocol,
  modelId,
  onChange,
  compact,
}: {
  protocol: ModelProtocol
  modelId: string
  onChange: (patch: { protocol?: ModelProtocol; model_id?: string }) => void
  /** 移动端:标签在上方、控件更高(触控目标) */
  compact?: boolean
}) {
  const opt = protocolOf(protocol) ?? PROTOCOLS[0]
  const label = compact ? "space-y-1.5" : "space-y-1"
  const ctl = compact
    ? "h-10 w-full rounded-md border border-input bg-transparent px-2.5 text-sm outline-none focus:border-primary/50"
    : "h-8 w-full rounded-md border border-input bg-transparent px-2 text-xs outline-none focus:border-primary/50"
  const saved = joinModel(protocol, modelId)
  return (
    <>
      <label className={`${label} block text-xs text-muted-foreground`}>
        协议
        <select
          aria-label="协议"
          className={ctl}
          value={protocol}
          onChange={(e) => onChange({ protocol: e.target.value as ModelProtocol })}
        >
          {PROTOCOLS.map((p) => (
            <option key={p.value} value={p.value}>
              {p.label}
            </option>
          ))}
        </select>
        <span className="block text-[11px] leading-relaxed">
          上游接口 <span className="font-mono">{opt.endpoint}</span>
          {opt.note && (
            <span className="block text-amber-600 dark:text-amber-400">{opt.note}</span>
          )}
        </span>
      </label>
      <label className={`${label} block text-xs text-muted-foreground`}>
        模型 ID(厂商的真实模型名)
        <input
          aria-label="模型 ID"
          className={`${ctl} font-mono`}
          placeholder={compact ? "如 deepseek-v4-pro" : "如 glm-5.4 / deepseek-v4-pro"}
          value={modelId}
          spellCheck={false}
          autoComplete="off"
          onChange={(e) => onChange({ model_id: e.target.value })}
        />
        <span className="block truncate font-mono text-[11px] text-muted-foreground/70">
          将保存为 <span className="select-all">{saved || `${opt.prefix}…`}</span>
        </span>
      </label>
    </>
  )
}

/** 列表里展示存储整串:前面带协议标签,整串本身保留(它是真正写进网关的值,排障要原样看)。
 *  认不出协议的写法不硬贴标签,只显示原串。 */
export function ModelIdCell({ litellmModel, className }: { litellmModel: string; className?: string }) {
  const split = splitModel(litellmModel)
  return (
    <span className={`inline-flex min-w-0 items-baseline gap-1.5 ${className ?? ""}`}>
      {split.recognized && (
        <span className="shrink-0 rounded border border-border px-1 py-px text-[10px] leading-4 text-muted-foreground">
          {protocolOf(split.protocol)?.short}
        </span>
      )}
      <span className="font-mono [overflow-wrap:anywhere]">{litellmModel}</span>
    </span>
  )
}
