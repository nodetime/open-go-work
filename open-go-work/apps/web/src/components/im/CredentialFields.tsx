/** 手动填写凭证的输入项列表(飞书/钉钉共用):label + 输入框,密钥类用 password。 */
export interface CredentialFieldSpec<K extends string> {
  id: string
  label: string
  key: K
  placeholder: string
  secret: boolean
}

export function CredentialFields<K extends string>({
  fields,
  values,
  onChange,
}: {
  fields: readonly CredentialFieldSpec<K>[]
  values: Record<K, string>
  onChange: (key: K, value: string) => void
}) {
  return (
    <>
      {fields.map((f) => (
        <div key={f.id}>
          <label htmlFor={f.id} className="text-xs font-medium">
            {f.label}
          </label>
          <input
            id={f.id}
            type={f.secret ? "password" : "text"}
            autoComplete="off"
            value={values[f.key]}
            placeholder={f.placeholder}
            onChange={(e) => onChange(f.key, e.target.value)}
            className="mt-1 h-9 w-full rounded-md border border-input bg-background px-2.5 font-mono text-[12px] outline-none focus:border-primary/50"
          />
        </div>
      ))}
    </>
  )
}
