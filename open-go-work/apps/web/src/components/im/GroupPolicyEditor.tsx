/** 群内响应范围 + 授权名单编辑(飞书/钉钉共用):两档单选即时保存,选「仅授权」时展开名单输入。 */
import { Button } from "@/components/ui/button"
import { scopeLabel, type GroupScope } from "@/lib/feishuModel"
import { cn } from "@/lib/utils"

export interface GroupPolicyEditorProps {
  /** 区分同页多个单选组与输入框 id,如 "feishu" / "dingtalk" */
  idPrefix: string
  scope: GroupScope
  onScopeChange: (scope: GroupScope) => void
  scopeHint: { everyone: string; allowlist: string }
  allowlistLabel: string
  allowlistPlaceholder: string
  allowlistFootnote: string
  draft: string
  onDraftChange: (value: string) => void
  draftError: string
  onSave: () => void
}

export function GroupPolicyEditor(props: GroupPolicyEditorProps) {
  const inputId = `${props.idPrefix}-allowlist`
  return (
    <>
      <fieldset>
        <legend className="text-xs font-medium">群里谁能指挥机器人</legend>
        <div className="mt-1.5 flex flex-wrap gap-2">
          {(["everyone", "allowlist"] as const).map((scope) => (
            <label
              key={scope}
              className={cn(
                "flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs transition-colors",
                props.scope === scope ? "border-primary/50 bg-primary/10" : "border-border hover:bg-muted/60",
              )}
            >
              <input
                type="radio"
                name={`${props.idPrefix}-scope`}
                className="accent-[var(--primary)]"
                checked={props.scope === scope}
                onChange={() => props.onScopeChange(scope)}
              />
              {scopeLabel(scope)}
            </label>
          ))}
        </div>
        <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
          {props.scope === "everyone" ? props.scopeHint.everyone : props.scopeHint.allowlist}
        </p>
      </fieldset>

      {props.scope === "allowlist" && (
        <div>
          <label htmlFor={inputId} className="text-xs font-medium">
            {props.allowlistLabel}
          </label>
          <textarea
            id={inputId}
            value={props.draft}
            onChange={(e) => props.onDraftChange(e.target.value)}
            rows={4}
            placeholder={props.allowlistPlaceholder}
            className="mt-1 w-full rounded-md border border-input bg-background px-2.5 py-2 font-mono text-[12px] outline-none focus:border-primary/50"
          />
          {props.draftError && <p className="mt-1 text-[11px] text-destructive">{props.draftError}</p>}
          <div className="mt-1.5 flex items-center justify-between gap-3">
            <span className="text-[11px] text-muted-foreground">{props.allowlistFootnote}</span>
            <Button size="sm" onClick={props.onSave}>
              保存名单
            </Button>
          </div>
        </div>
      )}
    </>
  )
}
