# open-go-work · Cloud Agents 云端工作台

> **open · go · work = 工作开放**——以开放的态度容纳工作,迎接未来。

说出目的,云端智能体直达:IM + Web 工作台,背后是同一群 Cloud Agents——它们有项目工作区、能读写代码跑命令、按方案审批后干活、按技能包扩展专长。你在 IM 里对话指挥,或打开网页坐进驾驶舱。

- IM 通道:微信已通(iLink 官方协议,合法不碰小号池),飞书/钉钉/企微在路
- Web 控制台:对话、文件、git、用量、审批,一屏全掌
- 执行核心:Claude Code CLI(CC)长驻进程池,多轮流式对话

```
IM(微信 iLink,可扩)──┐                      ┌── CC 会话池(长驻,stdin 流式)
               ├─→ FastAPI 编排层 ──→┼── 项目工作区(work/pN,三流布局)
浏览器(React)─┘        │            └── LiteLLM 网关(多上游模型)
                       └── SQLite:消息流水 / 轮次事件 / 方案 / 凭证
```

## 能力总览

**对话与执行**
- 双通道同源:IM 和网页连的是同一群云端智能体(项目/会话锚点统一,历史统一)
- 并发派活:进行中仍可继续发送,长驻池排队执行(Codex 式)
- /plan 方案审批流:先出方案 → 按钮批准 → 后台执行 → 结果回填;热审批模式下 CC 的权限请求/计划/提问实时递到网页审批卡(110s 无人应答自动拒绝)
- 过程可见:每轮的思考、工具调用、执行步骤随事件流上屏;Workflow 战役卡片实时展示多代理编排进度
- 消息回滚:长按任意一条消息「回滚到此刻」,CC 失忆重来(文本锚定,有自动备份)

**项目与工作区**
- 项目两级模型:项目 > 会话线,IM/网页各自选线互不打架
- 三流约定:`uploads/`(只读输入)、`deliver/`(交付物)、`tmp/`(草稿)、`repos/`(代码仓库)
- git 导入建项目:贴远端 URL 一键 clone 成项目;网页内 status/diff/commit/discard/push-pull 全套人类 git 操作
- 文件面板:工作区浏览/编辑/上传/删除,附件随消息发送

**技能生态**
- 技能包:技能 / 指令 / 专家 / 连接器四分结构 + hooks,在线编辑
- 三态路由:井号点名 > 关键词匹配 > 常驻随行(always_on)
- 斜杠指令:`/plan`、`/compact`、`包名:指令`,网页端 `/` 唤醒面板

**模型与网关**
- 模型目录 + LiteLLM 网关:多上游接入,alias 即模型名
- 会话级模型切换;附件自动切视觉模型;单条探测可用性
- 用量统计:项目/会话 token 明细、天×小时热力图、上下文占用仪表、缓存命中率

**平台运维**
- 定时任务:cron(附人话解释),prompt 派活 / script 受控脚本两类
- 命脉灯:IM(进)+ OSS(出)存活探测
- 凭证中心:密钥掩码管理 + 测活(AK 轮换友好)
- CC 运行时版本管理:升级/回退,后台装完自动验证
- Playwright 运行时管理:浏览器安装/残留清理/有头无头约定
- OSS 分享与技能包备份/恢复;「复制 CC 调度全貌」一键排障

## 对标:企业级 Agent Runtime(如实盘点)

> 以一道综合系统设计题为标尺:「Agent 运行 30 分钟以上复杂任务,支持 MCP/Skills、长期记忆、任务中断恢复、用户权限隔离,并能量化不同模型与 Harness 的效果」。逐维对照,不吹没做的。

| 维度 | 状态 | 已经有什么 | 还缺什么 |
|---|---|---|---|
| **30 分钟+长任务** | ✅ 已上线 | 单轮 4h 超时兜底;心跳汇报(长任务每档推送「还在干活」);CC 长驻会话池——stdin 流式多轮、免冷启动、池锁护占位 + sweeper 复查忙闲(ADR-004);忙时排队执行,消息不丢 | — |
| **MCP / Skills** | ✅ 已上线 | 技能包四分结构(技能/指令/专家/连接器)+ hooks 在线编辑;三态路由(井号点名 > 关键词 > 常驻);热审批 MCP:CC 的高危动作/计划/提问实时递到网页审批卡,110s 无人应答自动拒绝;GenUI 技能包(对话里生成可交互 UI 卡片) | — |
| **长期记忆** | ◐ 部分 | 项目工作区持久化(三流布局,跨重启);会话线 `/继续`(transcript resume);`turn_event` 全过程落库 + TraceID 全链穿透(哪轮调了什么工具、耗时多少,事后可查);项目级 CLAUDE.md/hooks/skills 随工作区继承 | 跨会话结构化记忆沉淀(记忆库、自动摘要入档)没有专职机制,靠 CC 原生 + 工作区文件 |
| **任务中断恢复** | ✅ 已上线 | 服务重启三保险:悬挂 sending 清扫 + 被打断消息补告(告知重发)+ 池 fatal 收口(杜绝孤儿 CC 最长 4h);消息回滚——任意消息「回滚到此刻」,文本锚定 + 自动备份(ADR-006);平台派会话 id(ADR-007):重启后 resume 锚点不丢 | — |
| **用户权限隔离** | ◐ 部分 | 每个 sender 独立项目工作区(`work/pN`,互不可见);权限分层——plan 只读调研 / 批准后执行轮全放行(收口靠工作区隔离,IM 通道无人点确认);热审批人工闸兜高危动作;管理台账号鉴权 + 凭证掩码 + AK 测活 | 多租户**硬**隔离(每租户独立容器/文件系统)依赖容器化执行面,未启动 |
| **Benchmark 量化** | ◐ 部分 | 模型目录 + 单条 probe(连通性/延迟);LiteLLM 网关用量(token/费用,项目×会话×天);轮级事件 + TraceID + Langfuse 追踪——不同模型/通道的耗时、工具序列、成本可回放对比 | 标准任务集跑分(同一 benchmark × 模型 × Harness 的系统化对比)未建,现有是「观测」不是「基准」 |
| **容器化执行面** | ○ 未启动 | 方案已定稿归档:控制面共享 + 执行面每租户 compose project,容器后端接口可换,K8s 三触发器(ADR-008 位) | 代码未动,等开工令;上线后补齐权限隔离的硬隔离与弹性 |

**一句话现状**:六维里 **3 绿 3 半**——长任务、MCP/Skills、中断恢复是企业级水位;记忆、隔离、量化各有「够用的观测与软机制」,补齐三块的公共前置正是**容器化执行面**(硬隔离 + 可复现环境 + 基准跑分的地基)。

## 架构

**Monorepo · 前后端分离**:后端 Python(轻量 DDD 四层 + TDD),前端 React + TS + Tailwind v4 + shadcn/ui。

```
open-go-work/
├── apps/
│   ├── server/                 # 后端:FastAPI(uv 虚拟项目,平铺布局)
│   │   ├── src/
│   │   │   ├── domain/         # 纯 Python:路由/策略/值对象(零框架)
│   │   │   ├── application/    # 用例 + 端口 Protocol(PlanService、RewindService…)
│   │   │   ├── infrastructure/ # iLink 桥、CC 池、gitops、SQLite(SQLAlchemy 2.0)、OSS
│   │   │   ├── api/            # 薄路由 + Pydantic DTO(只做协议转换)
│   │   │   ├── main.py         # 组装根:依赖注入 app.state,托管前端静态
│   │   │   └── config.py
│   │   ├── tests/              # 单测 + 集成 + 架构契约测试(500+)
│   │   ├── migrations/         # Alembic
│   │   └── data/work/pN/       # 各项目工作区(三流布局;不进 git)
│   └── web/                    # 前端:Vite + React + TS + Tailwind + shadcn
│       └── src/{components,pages,lib}/
└── docs/adr/                   # 架构决策记录(ADR-001 ~ 007)
```

**分层红线**(AST 契约测试锁死,违规必红):`api → application → domain` 单向依赖,上层不 import infrastructure——所有基础设施经组装根 `main.py` 注入 `app.state`。

**关键机制**(详见 `docs/adr/`):

| ADR | 机制 |
|---|---|
| 001 | 轮次事件表 `turn_event`:中间过程落库,IM 回执外键闭环,网页刷新不丢过程 |
| 002 | 项目三流布局(uploads/deliver/tmp/repos)+ 项目级 hooks |
| 003 | Workflow 外化:多代理编排事件实时落库,战役卡片可视化 |
| 004 | CC 长驻会话池:stdin 流式多轮,空闲回收,下条消息免冷启动 |
| 005 | 设置两层:配置时(定义)与运行时(凭证/网关)分离 |
| 006 | 回滚文本锚定:界面显示什么消息就回滚到它之前,治轮号错位 |
| 007 | CC 会话 id 平台派生:`--session-id` 接管出生证,微信/网页锚点先行 |

**消息流水(双向审计)**:`message_record` 每条消息入站一行 + 出站一行,出站经 `in_reply_to` 关联;每轮 assistant 消息带 IM 送达回执(已送达/投递失败,含时刻)。

## 快速开始

> **本地一键启动**(推荐):仓库根目录 `./ogw up`,只需填模型地址与 key,详见 **[deploy/local/](deploy/local/)**。

> **生产单机部署**:三条命令一站式(新机/升级/体检),见 **[deploy/](deploy/)**——
> systemd unit 模板、全量 env 样例、验证关卡全在那里。以下为开发姿势。

```bash
# 后端
cd apps/server && cp ../deploy/env.example .env   # 按需改(ADMIN_KEY 必设)
uv sync --group dev
uv run uvicorn --app-dir src main:app --host 0.0.0.0 --port 8300

# 前端(开发)
cd apps/web && npm install && npm run dev      # /api 自动代理到 8300

# 前端(构建;server 检测到 ../web/dist 自动托管)
cd apps/web && npm run build
```

首次绑定:浏览器开 `/` 登录 → 管理台「绑定微信」→ 生成二维码 → 机器人号扫码。生产部署:systemd user unit 托管(改完 commit → restart → 确认启动完成日志)。

## 工程门禁(CI 即红线)

| 命令 | 门禁 |
|---|---|
| `uv run ruff check src tests` | lint |
| `uv run mypy src` | 类型(domain 层 strict) |
| `uv run pytest` | 500+ 测试,含 `test_architecture.py` 分层契约(负向验证过:注入违规必红) |
| `npm run build`(web) | tsc 严格检查 + 构建 |
| `npm test`(web) | node --test 单测(turns 合并协议等) |

> 平铺多顶级包布局下 import-linter 需要单一根包,分层契约以 pytest 架构测试实现。

## 已知边界(如实)

- iLink 协议早期(SDK 0.3.5+),接口可能变化
- `apps/server/data/` 等同账号会话与审计数据,勿提交仓库(已 gitignore)
- LiteLLM 网关按需启动:无网关条目时走直连模型
- 执行面容器化(多租户硬隔离/可复现环境/基准跑分的地基)未启动,方案已定稿等开工
- 长任务在单机 systemd 进程模型下运行:宿主重启 = 在途轮排干中断(有补告与恢复,无检查点续跑)
