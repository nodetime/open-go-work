# 设计：项目多会话 + 模型网关（LiteLLM 内嵌）

- 日期：2026-09-23
- 状态：待审阅
- 范围：apps/server + apps/web
- 关联提交：db1ae74（项目制控制平面）、ced4a9d（模型路由）、16b35d6（对话页会话列表）

## 1. 背景与目标

### 1.1 现状问题

1. **项目与会话焊死**：`project_session` 表以 `project_id` 为主键，单槽位，每次执行返回的
   cc session_id 直接覆盖旧值（`repositories.py:186-194`）。切换项目 = 切换会话，
   无法在一个项目内重开、并行、回看历史线。
2. **模型配置是环境变量**：仅 `WXROT_CLAUDE_MODEL`（全局默认）与 `WXROT_VISION_MODEL`
   （附件路由）两个 env（`config.py:48-52`），无数据库持久化、无管理台界面、无模型枚举。
   换模型要登服务器改 `.env` 并重启。
3. **Web 对话链路能力缺口**：`POST /api/chat` 只传 `text + session_id + cwd`
   （`routes.py:163-165`），不带技能包、不走路由——模型路由与技能包仅在微信链路生效。

### 1.2 目标

- **G1 会话一等实体**：一个项目下可建任意多会话；支持重开（A）、并行任务线（B）、
  存档回看（C）、微信与 Web 各走各的线（D）四种场景。
- **G2 默认行为零变化**：不使用新命令时，发消息仍进「当前会话」，与现状完全一致。
- **G3 模型可配置可切换**：模型列表在管理台维护（增删改、默认/视觉标记），
  支持全局默认 + 会话级覆盖；微信端 `/模型` 命令、Web 端下拉均可切换。
- **G4 LLM 网关内嵌**：server 托管 LiteLLM proxy 子进程（127.0.0.1），
  管理台配置热生效，CC 经网关访问任意 provider 的模型；网关不可用时 CC 自动回退直连。

### 1.3 非目标（本次不做）

- `DELETE /api/projects` 仍保持 501。
- 网关侧的计费、限额、多密钥池面板。
- 会话归档/批量管理、跨项目移动会话。
- 多 sender 并发写同一项目的会话指针仲裁（单写者假设维持现状）。

## 2. 现状关键事实（设计依据）

| 事实 | 位置 |
|---|---|
| Project : Session = 1:1，单槽位覆盖写 | `infrastructure/repositories.py:104-113,186-194` |
| 无常驻 CC 进程，`claude -p --resume <sid>` 每次新起 | `infrastructure/claude_runner.py:52-92` |
| 会话历史从 CC 转录 JSONL 读取 | `infrastructure/transcripts.py:16-55` |
| 模型路由判定点：带附件 → vision_model | `application/process_message.py:94` |
| `--model` 拼参点：单次路由 > 全局默认 > CLI 默认 | `infrastructure/claude_runner.py:66-67` |
| `message_record.project_id` 从未写入（过滤恒空） | `repositories.py:248-285` |
| 遗留默认项目 `cwd='..'` 相对路径 | e006 迁移、实测库 project#1 |
| 微信 `/切换` 只移 `sender_state.current_project_id` 指针 | `process_message.py:152-159` |

## 3. 总体架构

```
┌─ apps/web ─────────────────────────────────────────────┐
│ 对话页：项目 > 会话树 + 模型下拉     设置/模型页：CRUD   │
└──────────────┬─────────────────────────────────────────┘
               │ /api/chat{session_id} /api/sessions /api/models
┌─ apps/server ┼─────────────────────────────────────────┐
│  ProcessMessage ──resolve_model──> ClaudeRunner         │
│       │                              │ env: ANTHROPIC_BASE_URL
│  SessionStore(新)                    │      + --model <alias>
│       │                              ▼
│  ModelConfigStore(新) ──渲染yaml──> LiteLLM 子进程       │
│                                      127.0.0.1:4600      │
│                                      （无启用条目则不启动）│
└────────────────────────────────────────────────────────┘
               ▼
        claude -p --resume <sid> --model <alias>   （cwd = 项目工作区）
```

核心原则：

- **微信端 = 指针模型**：`project.current_session_id` 指向「当前线」，命令只移指针。
- **Web 端 = 显式携带**：前端持有所选会话 id，`/api/chat` 请求体带上，不依赖指针。
  微信与 Web 因此天然互不干扰（场景 D），无需按通道分指针。
- **网关按需存在**：`model_config` 无启用条目 → 网关子进程不启动 → CC 走原有直连 env，
  升级后系统行为与旧版 100% 一致。

## 4. 数据模型与迁移（e008）

### 4.1 新表 `chat_session`

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK | |
| `project_id` | FK → project.id, NOT NULL, 索引 | |
| `title` | TEXT NOT NULL DEFAULT '' | 首条消息截 20 字自动生成，可改 |
| `cc_session_id` | TEXT, 可空 | CC 转录 session id；空 = 尚未执行过 |
| `model_alias` | TEXT, 可空 | 会话级模型覆盖（逻辑引用 `model_config.alias`） |
| `created_at` / `updated_at` | | |

### 4.2 新表 `model_config`

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK | |
| `alias` | TEXT UNIQUE NOT NULL | 显示名，亦为 litellm `model_name` 与 `--model` 值 |
| `litellm_model` | TEXT NOT NULL | 如 `openai/glm-4.7`、`deepseek/deepseek-chat` |
| `base_url` | TEXT, 可空 | 自定义端点（自建/代理） |
| `api_key` | TEXT, 可空 | 明文存本地 SQLite（单机自用产品，见 §10 安全） |
| `is_default` | INT DEFAULT 0 | 全局默认，应用层保证至多一个 |
| `is_vision` | INT DEFAULT 0 | 附件路由目标，应用层保证至多一个 |
| `enabled` | INT DEFAULT 1 | 停用即时从网关配置移除 |
| `remark` | TEXT DEFAULT '' | 用途备注 |
| `created_at` / `updated_at` | | |

### 4.3 既有表变更

- `project` 加列 `current_session_id`（FK → chat_session.id，可空）。
- `message_record` 加列 `session_id`（可空）；`record_inbound/record_outbound`
  签名增加 `project_id`、`session_id` 参数并落库 —— 修复项目流水过滤恒空的存量 bug。
- 删除遗留单槽位表 `project_session`（数据已迁入 `chat_session`）。

### 4.4 数据迁移

1. 每个有 `cc_session_id` 的旧 `project_session` 行 → 插入 `chat_session`
   （title='历史会话'），对应 `project.current_session_id` 指向它。
2. `cwd` 为相对路径（如遗留的 `'..'`）的项目 → 修正为
   `<work_root>/p{id>` 绝对路径并 `mkdir -p`。
3. `model_config` 种子：若 `WXROT_VISION_MODEL` / `WXROT_CLAUDE_MODEL` 有值，
   各生成一条**停用**条目（alias 取 env 值），供用户在管理台补全后启用——
   不自动启用，守住「升级零变化」。
4. 遗留表 `conversation`、`user_pack` 一并清理（e006 起已无读写）。

## 5. 模型解析与 CC 执行

### 5.1 解析规则（`resolve_model(session, has_attachments)`）

```
1. has_attachments 且存在启用的 vision 条目
   且（会话覆盖为空 或 会话覆盖模型本身非视觉） → vision 条目
2. 会话覆盖 model_alias 存在且启用            → 会话覆盖
3. 存在启用的默认条目                          → 默认条目
4. 否则                                        → None（不传 --model）
```

规则 1 的语义：附件安全网优先于用户选择，但用户选了视觉模型则不再切换。
替换现有 `process_message.py:94` 的判定点，微信与 Web 链路共用（修复 Web 缺口 G-3）。

### 5.2 CC 执行参数（`claude_runner.py`）

- 解析结果非空 → `--model <alias>` **并**注入子进程 env：
  `ANTHROPIC_BASE_URL=http://127.0.0.1:<port>/`、`ANTHROPIC_API_KEY=<网关master key>`。
- 解析结果为空 → 不传 `--model`，不注入 env → CC 沿用进程继承的直连配置。
- **env 注入与 `--model` 严格绑定**：管理台配的模型必走网关，未配置走原生默认，
  消除「base_url 指向网关但模型名网关不认识」的错配。
- 网关未运行而解析结果非空（不应发生的防御分支）→ 记 ERROR 日志并降级为不传 `--model`
  直连执行，同时回复中标注模型未生效。

### 5.3 Web `/api/chat` 对齐

请求体增加可选 `session_id`（缺省 = 项目当前指针）；执行链路与微信共用
`ProcessMessage` 的技能包路由 + 模型路由，仅回复通道不同。

## 6. LiteLLM 网关生命周期（`infrastructure/model_gateway.py` 新增）

- **启动**：server 启动时，`model_config` 存在启用条目 → 渲染
  `data/litellm.yaml`（model_list + master key）→ spawn
  `litellm --config data/litellm.yaml --host 127.0.0.1 --port 4600`（端口可配
  `WXROT_GATEWAY_PORT`）→ 轮询 `/health/liveliness` 直至就绪（上限 30s）。
- **配置变更**：模型 CRUD 提交后 → 重渲染 yaml → SIGTERM 旧子进程 → 重 spawn →
  就绪等待。期间新执行的 CC 若解析到模型且网关未就绪 → 按 §5.2 防御分支降级。
- **关闭**：随 server 进程退出（systemd unit 同生命周期，信号传递杀子进程）。
- **状态暴露**：`GET /api/models` 返回 `gateway: {state: off|starting|running|failed,
  port}`，管理台顶部展示。
- **master key**：启动时随机生成（进程内存），仅注入 CC 子进程 env 与 litellm 启动参数，
  不落盘。
- **依赖**：`litellm[proxy]` 作为 server 可选依赖；未安装时管理台模型页给出安装指引，
  网关保持 off。

## 7. API 变更汇总

| 方法 + 路径 | 说明 |
|---|---|
| `GET /api/projects/{id}/sessions` | 会话列表（title、有无 cc_session_id、model、updated_at） |
| `POST /api/projects/{id}/sessions` | 新建会话（可选 title），不移动指针 |
| `PATCH /api/sessions/{sid}` | 改名 / 改会话模型 |
| `POST /api/projects/{id}/sessions/{sid}/select` | 设为当前（微信 `/会话 N` 后端同款） |
| `GET /api/sessions/{sid}/history` | 读该会话 cc_session_id 的 CC 转录（原项目级端点改造） |
| `POST /api/chat` | body 增 `session_id`；链路对齐（packs + 模型路由） |
| `GET/POST /api/models`、`PATCH/DELETE /api/models/{id}` | 模型 CRUD + 网关状态 |

`GET /api/messages` 的 `project_id` 过滤自本次起真实生效，新增 `session_id` 过滤参数。

## 8. 交互设计

### 8.1 微信命令（`process_message` 扩展）

| 命令 | 行为 |
|---|---|
| `/新会话` | 当前项目建会话 + 移指针；回「已开新会话 #N」 |
| `/会话` | 列当前项目最近 10 条（序号、标题、相对时间、●当前）；回数字切换，回 0 取消 |
| `/模型` | 列启用模型（序号、alias、备注、默认/视觉标记）；回数字设为当前会话模型，回 0 清除会话覆盖 |

普通消息（默认路径）：进 `current_session_id`；指针为空则自动建会话（保持现状体感）。
井号词 `#项目名` 切项目后，消息进该项目的当前会话。

### 8.2 Web

- **对话页**：左侧由「项目列表」升级为「项目 > 会话」两级树，当前会话高亮，
  顶部「+ 新会话」；顶栏模型下拉（作用于所选会话，含「跟随默认」项）；
  发送请求携带所选 `session_id`。
- **模型管理页**（NAV 新增「模型」）：表格 CRUD；默认、视觉为单选标记；
  api_key 输入密文显示；页顶网关状态条（off/starting/running/failed + 端口）。
- **项目页**：详情显示当前会话名；流水区按修复后的 `project_id` 过滤，
  支持再按会话下拉过滤。

## 9. 错误处理

| 场景 | 处理 |
|---|---|
| 网关子进程启动失败/超时 | state=failed，日志含 stderr 摘要；CC 按 §5.2 降级直连；管理台红条提示 |
| CC 经网关执行报错（provider 4xx/5xx） | 沿用现有去 session 重试一次的逻辑；仍失败回复用户「模型 X 执行失败，可 /模型 换线」；不自动跨模型 fallback（YAGNI） |
| 会话模型别名已被删除/停用 | `resolve_model` 视为无覆盖，回退默认；不报错 |
| 执行中切换会话指针 | 仅影响下一条消息（无进程可杀），接受此语义 |
| `/会话` 回数字越界/超时 | 超时窗（沿用聚合器 2 分钟）后自动失效，回「已取消」或静默 |
| LiteLLM 未安装 | 网关 off，模型页展示安装指引，其余功能不受影响 |

## 10. 安全

- 网关仅监听 `127.0.0.1`，不对外暴露；master key 进程内存生命周期。
- `api_key` 明文存本地 SQLite：单机自用产品的取舍；文档注明若未来多租户需加密。
- 管理台全部端点沿用现有 `X-Admin-Key` 鉴权，模型 CRUD 不额外豁免。

## 11. 测试策略

- **单元（表驱动）**：`resolve_model` 全规则分支（含 vision 与会话覆盖交叉）；
  `chat_session` store CRUD + 指针迁移；`model_config` 唯一性约束（default/vision 至多一）。
- **契约**：`claude_runner` 参数组装——有模型 → 网关 env + `--model`；无 → 直连；
  防御分支降级路径。
- **迁移测试**：旧 `project_session` → `chat_session` + 指针；`cwd` 相对路径修正；
  env 种子条目生成且停用。
- **集成（标记 slow，CI 可跳）**：真实拉起 litellm 子进程，经网关调一次 mock provider，
  验证 anthropic 端点格式（tool use + streaming 冒烟）。
- **回归**：不配任何模型时，`/api/chat` 与微信链路行为与旧版一致（零变化原则的自动化守卫）。

## 12. 风险与开放问题

| 风险 | 缓解 |
|---|---|
| LiteLLM anthropic 兼容端点对 **tool use + streaming** 的转换质量（CC 重度依赖） | 集成冒烟测试前置；失败则该模型条目停用回直连，不影响其他能力 |
| 非 Anthropic 系 provider 经转换后 CC 工具调用退化 | 模型条目 remark 标注实测结论；网关可选直通模式（base_url 直指 provider 的 anthropic 兼容端点，litellm 仅做转发） |
| litellm 依赖体积与启动时间 | 可选依赖 + 就绪超时 30s + off 状态透明 |

## 13. 实施切分建议（供 writing-plans 展开）

1. e008 迁移 + 存储层（chat_session / model_config / 流水落库修复 / cwd 修正）
2. `resolve_model` + `claude_runner` env 绑定（先不接网关，直连模型名验证切换）
3. 微信命令 `/新会话` `/会话`（会话侧先可用人肉配 env 模型）
4. LiteLLM 网关生命周期 + `/模型` 命令
5. Web：对话页会话树 + 模型下拉
6. Web：模型管理页 + 网关状态
7. 集成冒烟 + 回归守卫
