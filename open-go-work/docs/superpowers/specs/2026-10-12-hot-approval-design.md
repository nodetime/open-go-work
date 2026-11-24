# 热审批(Hot Approval)设计——Web 端一段式 plan/问答/放行

日期:2026-10-12 · 状态:已批准(四连 spike 实证后开工)

## 背景

无头 `claude -p` 下,权限请求/ExitPlanMode/AskUserQuestion 的应答权可以经
`--permission-prompt-tool`(MCP 工具)外移到宿主。四轮 spike 实证(/tmp/open-go-work-spike/):

1. plan 模式裸跑:glm-5.3 走内置计划文件,ExitPlanMode 需明确指令才调
2. 权限请求过桥:请求全量到宿主,deny/allow 裁决被尊重
3. ExitPlanMode 过桥:计划全文到宿主,allow 后**同进程**直接执行(零 resume)
4. AskUserQuestion 过桥:问题+选项全量到宿主;宿主 deny+message 可**代答**,模型照办

价值:Web 端人在场,把「两段式(plan 文本 → 按钮 → resume 冷启动)」升级为
「一段式热审批」——同进程无缝续跑,且执行段每个写操作可逐个放行。

## 组件

```
Web 审批卡(计划卡/选项卡/放行卡,ChatPage 轮询)
   ↕ GET /api/approvals + POST /api/approvals/{id}/decide
主 server FastAPI(application/approval_service.py:内存审批表+TTL)
   ↕ POST/GET /api/internal/approvals(X-Bridge-Token,仅本机)
审批桥 approve_bridge.py(独立 stdio 脚本,纯 stdlib,CC 子进程)
   ↕ MCP JSON-RPC(--permission-prompt-tool mcp__open-go-work__approve)
claude -p --permission-mode plan --mcp-config approve-mcp.json --strict-mcp-config
```

- 桥脚本 zero-dep(被 CC 以 /usr/bin/python3 拉起,不可用 venv);token/url 读
  `~/.config/open-go-work/approve-bridge.json`(server 启动时生成,600)
- 挂载配置 `~/.config/open-go-work/approve-mcp.json` 静态生成;runner.run() 增
  `approval: bool = False`,为真时 argv 追加三件套,fingerprint 计入
- 审批表仅内存:重启丢 pending → 桥取不到裁决 → 自动超时 deny,自洽

## 三种卡

| 工具 | 卡形态 | 裁决 |
|---|---|---|
| ExitPlanMode | 计划全文(markdown) | allow / deny |
| AskUserQuestion | 问题+选项按钮 | deny+message「用户已选择:X」(代答) |
| Write/Bash/… | 工具名+参数摘要 | allow(单次)/ deny |

## 降级链(关键)

审批窗口(默认 120s,可配)无人应答 → 桥 deny「用户未响应」→
plan 段以文本收尾 → 现有 PlanStore 两段式接住(按钮批准走 resume)。
一段式优先,两段式兜底,任何路径用户都有出路。CC 侧 MCP 调用超时用
env MCP_TIMEOUT 抬高(开工首个 spike 验证具体上限)。

## 边界与安全

- 微信端不动(两段式+文本多轮是 IM 原生形态);第一版审批卡 Web only
- 内部端点仅 127.0.0.1 语义 + X-Bridge-Token;桥提交的 input 落表前过 `_redact`
- 架构红线:approval_service 属 application 不碰 infrastructure;桥是独立脚本

## 测试

桥(fake HTTP 的 JSON-RPC 循环单测)、approval_service(创建/裁决/超时/TTL)、
API(token 鉴权/两套端点)、runner(approval 参数进 argv+fingerprint)、
E2E 手测(restart 后 Web 发起 plan → 卡批准 → 同进程执行)。
