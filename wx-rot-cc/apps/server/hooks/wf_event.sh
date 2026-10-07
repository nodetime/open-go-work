#!/bin/sh
# CC 项目级 hook(ADR-003 二期):PostToolUse(Workflow/Agent)→ 唤醒服务 watcher。
# 只写进各项目的 .claude/settings.json,绝不触碰用户全局 ~/.claude/settings.json。
# 密钥运行时读服务 .env——hook 命令行与项目文件里零密钥。
# 纪律:必须秒回(curl 后台 + 短超时),hook 阻塞会卡住 CC 的工具循环。
INPUT=$(cat)
SID=$(printf '%s' "$INPUT" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
echo "$(date '+%F %T') sid=$(printf '%.8s' "$SID")" >> /tmp/wf-hook.log  # 通道留痕:hooks 失效可第一时间发现(%.8s 是 POSIX 写法,sh/dash 下 ${SID:0:8} 会 Bad substitution)
KEY=$(grep '^WXROT_ADMIN_KEY=' '/home/admin/workspace/tech-research/wx-rot-cc/apps/server/.env' 2>/dev/null | cut -d= -f2)
if [ -n "$SID" ] && [ -n "$KEY" ]; then
  curl -s -m 2 -X POST \
    -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
    -d "{\"session_id\": \"$SID\"}" \
    "http://127.0.0.1:8300/api/internal/workflow-events" >/dev/null 2>&1 &
fi
exit 0
