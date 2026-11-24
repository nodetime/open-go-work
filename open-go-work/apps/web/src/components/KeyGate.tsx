import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { login } from "@/lib/api"

/** 管理台登录:账号 + 密码,成功后 key 存 localStorage。 */
export function KeyGate({ onSaved }: { onSaved: () => void }) {
  const [user, setUser] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState("")

  async function submit() {
    if (!user || !password) return
    try {
      await login(user.trim(), password)
      setError("")
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : "登录失败")
    }
  }

  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle className="text-base">open-go-work · 登录</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <Input
          placeholder="账号"
          value={user}
          onChange={(e) => setUser(e.target.value)}
          autoComplete="username"
        />
        <Input
          type="password"
          placeholder="密码"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          autoComplete="current-password"
        />
        {error && <p className="text-sm text-destructive">{error}</p>}
        <Button onClick={submit} className="w-full">
          登录
        </Button>
      </CardContent>
    </Card>
  )
}
