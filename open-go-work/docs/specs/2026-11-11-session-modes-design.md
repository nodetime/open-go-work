# 会话三模式设计:auto / plan / 全放权

> 2026-11-11 · 状态:已实现 · 上游:用户指令「平台对话支持三个模式」
> 一句话:每条会话线可选 CC 的权限行为模式——自动干活 / 先方案后动手 / 零询问全放权。

## 1. 三模式语义

| 模式 | 平台值 | CC 参数 | 行为 | 风险位 |
|---|---|---|---|---|
| 自动(默认) | `auto` / 存 NULL | `--permission-mode bypassPermissions` | 直接干活边干边汇报(009e5ac 热修语义固化) | 权限收口靠项目工作区隔离 |
| 方案 | `plan` | `--permission-mode plan` | 每轮只读调研出方案,用户「批准」后才动手(复用现有两段式) | 老会话粘滞,见 §5 |
| 全放权 | `bypass` | `--permission-mode bypassPermissions` | 与 auto 同参;区别在显式确认+⚠️警示+档案尾留痕(意图与审计层) | 最高;切换需确认 |

**关键现实修正(实现期发现)**:无头 `-p` 模式下 CLI 权限确认提示无处弹,
default/acceptEdits 的工具调用全被拒(用户实报「auto 模式毛都干不了」,
009e5ac 热修全线切 bypassPermissions)。因此 auto 的语义 = 显式 bypass,
而非「不传参继承全局 defaultMode」——后者在本平台的执行形态下不可用。

存储 NULL 语义 = 自动:所有存量会话天然落在 auto,零迁移心智(清列即全回 auto)。

## 2. 现状盘点(实现前的管道基础)

- `ClaudeCliRunner.run()` 已有 `permission_mode` 参数,argv 拼 `--permission-mode`;池指纹已含 permission_mode(`claude_runner.py`)→ 切模式自动换进程生效。
- `/plan` 两段式已存在:plan 调研(`permission_mode="plan"`)→ 批准词劫持(「批准/取消」)→ bypassPermissions 执行(`_execute_plan`,009e5ac)。
- 会话级设置范式已存在:会话级模型(`ChatSession.model_alias` + `SessionStore.set_model` + `SessionPatchIn` exclude_unset + `/模型` 数字菜单)——模式完全同构复刻。

**结论:不新造执行机制,只加「会话级模式状态 + 两处传参 + 两个切换入口 + plan 轮的方案-审批衔接」。**

## 3. 架构设计

### 3.1 数据层

- `chat_session` 表加列 `permission_mode TEXT NULL`(e013 增量迁移,同 e010 范式;新库由 Store `create_all` 出最新版)。
- `ChatSession`(`domain/session.py`)+ `permission_mode: str | None = None`。
- `SessionStore` Protocol + 实现 + `set_permission_mode(session_id, mode | None)`。

### 3.2 领域层(`domain/permission_mode.py`,纯函数零 IO)

```python
MODES = {"auto", "plan", "bypass"}
# auto 与 bypass 同 argv 是无头 -p 的现实(009e5ac):「能干活」基线即 bypass
TO_CC_ARGV = {"auto": "bypassPermissions", "plan": "plan", "bypass": "bypassPermissions"}
def normalize(value)   # 校验归一,非法值兜底 None(auto)
def cc_arg(value)      # 传 runner 的 argv 值;None/非法 → auto 基线
def label(value)       # 中文展示名:自动/方案/全放权
```

### 3.3 执行链传参(两处)

- IM 链 `process_message._run_turn`:读 `session.permission_mode` → `cc_arg()` → `_run_with_heartbeat(permission_mode=...)`。
- Web 链 `routes.chat`:`claude.run(...)` 补 `permission_mode=cc_arg(session.permission_mode)`。

### 3.4 plan 模式的轮转衔接(复用两段式)

plan 模式下普通消息的轮:CC plan 模式跑完 → 终态文本即方案 → `PlanStore.create_pending` →
回复带「批准/取消」尾巴 → 既有审批词劫持接住(IM 零新增;web 在 ChatOut 附 `plan_id`,
前端渲染按钮走既有 plans 端点)→ 批准后 `_execute_plan` 同款 resume + bypassPermissions。

### 3.5 IM 入口(`/模式` 指令)

- `_KNOWN_SLASH` + `"模式"/"mode"`;`/模式` 无参出数字菜单(`PendingChoices` kind `"mode"`),`/模式 2` 直达。
- 切换回执带模式说明;全放权前缀 ⚠️;老线切 plan 附「若未生效请 /新会话」。
- 档案尾(🏷 行)非 auto 追加 `· 📋方案` / `· ⚡全放权`。
- `_WEB_GUIDED_SLASH` + `mode` 引导。

### 3.6 Web 入口

- `SessionPatchIn`/`SessionItem` + `permission_mode`(exclude_unset,NULL=回 auto);PATCH 消费(非法值 422)。
- 会话头部三段切换器 ⚡自动 / 📋方案 / 🔓全放权;切全放权弹确认;plan 轮回复卡渲染批准/取消按钮。

## 4. 已拍板的三个决策点

1. **挂会话级**(与「会话级模型」同构;项目级后续一行升级,YAGNI)。
2. **plan 复用两段式审批流**,不新增热审批通道。
3. **auto = bypassPermissions**(009e5ac 热修语义固化;设计原拟「不传参继承
   全局」,实现期被无头 -p 现实推翻——确认提示无处弹,不显式 bypass 干不了活)。
   存储仍 NULL=auto,回滚=清列,零配置项。

## 5. 已知边界(如实)

- **CC 模式粘滞**(PlanService 实测,CC 2.1.296):default 老会话 `--resume` 时 `--permission-mode plan` 不生效。对策:旗标+提示词双保险(`PLAN_MODE_HINT`)+ 文案提示 `/新会话` 兜底。
- **全放权是危险模式**:零询问含 rm/外发。护栏=确认+留痕+警示,不做白名单。
- 模式只影响新起的轮;在途轮不受切换影响(池指纹天然保证)。

## 6. 验收

1. 门禁四绿:`ruff` / `mypy` / `pytest` / `npm run build`。
2. 手验:`/模式 2` → 发「建 hello.txt」→ 出方案不落盘 → 「批准」→ 落盘+汇报;`/模式 3` 零询问直达;`/模式 1` 回现状。
3. Web:调度全貌(`cc-dispatch`)可见 `--permission-mode` argv。
4. 发版走 `deploy/update.py`(含迁移与重启)——不手动 restart。

## 7. Web 交互定稿(实现补充)

- 旧「💬对话/📋Plan」ephemeral 开关(单次生效)升级为**会话三模式循环器**:
  💬自动 → 📋方案 → ⚡全放权,点按或 Shift+Tab 循环,PATCH 持久到会话;
  方案=琥珀色、全放权=红色(危险色),切全放权弹确认门。
- ephemeral planMode 移除:/plan 前缀单次方案流保留(老管线);会话级方案
  模式轮复用既有 PlanCard(按钮审批 + 3s 轮询),ChatOut.plan_id 驱动挂卡。
