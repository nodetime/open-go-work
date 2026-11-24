# ADR-010 · 平台层 Agent 编排(预案)

日期:2026-10-17 · 状态:**预案(搁置待启动,机会触发)**——本文只存档方向与信号,不做任何承诺;启动时另立正式 ADR 覆盖或修订本文

## 背景:2026-10 外部环境变了什么

Claude Code CLI(2.1.29x → 2.1.301)编排能力密集演进,三层控制面成型:

| 层 | 原语 | 版本锚点 |
|---|---|---|
| 编排 | Workflow 工具:`pipeline()` / `parallel()` / `phase()` 确定性编排几十~上百后台 agent;`resumeFromRunId` 断点续跑(已完成 agent 复用缓存);agent 产出可 JSON schema 约束 | 2.1.2xx 起,2.1.301 修跳步假成功 |
| 协作 | Agent Teams:常驻队友 + `SendMessage` 跨会话/跨 agent 通信;后台 agent 完成自动通知;`claude agents` 云端托管 | 2.1.224 起 |
| 治理 | 三层控制:全局环境变量(`CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL`)→ 单代理 frontmatter(`effort` / `autoCompactWindow` / `permissionMode`)→ **运行时 hook(`agent.spawn` 可拒绝/改写 prompt+model)** | 2.1.292 / 2.1.296 / 2.1.300 |
| 人机 | Workflow 启动需显式 opt-in;`AskUserQuestion` 结构化提问(多题+自由输入);plan mode 两段式 | 稳定 |

open-go-work 现状对位:单 CC 长驻池(ADR-004);IM 天然是人闸(审批卡即 AskUserQuestion 的平台化);MCP 通道(pilot)已通;wechat-post 流水线已在单会话内全链跑通(3.5 分钟巡航速度实测)。

## 模糊的整体想法(原样存档,未收敛)

**平台从「托管一个 CC 数字员工」升级为「编排多个 CC 数字员工」**:平台层握 Workflow 脚本,微信端做人闸。

形态草图:

```
用户在微信:「用 workflow 干 X」            ← 人闸 1(opt-in)
 → 平台翻译成编排脚本(模板库 or 自然语言→脚本)
 → 多 agent 在隔离工作区/容器并行 + 流水线接手
 → 决策点回微信审批卡                      ← 人闸 2(拍板)
 → 产物落 deliver/ + 摘要回 IM + 附件镜像(ADR-009)
```

治理原则(想清楚的部分):**风控挂 hook,不写死编排**——`agent.spawn` 改写权做三件事:强制模型/档位降级、注入安全守则、拦截越权工具调用。平台只治理,不参与流程本身。

## 候选首批场景(启动时挑一个打样)

1. **公众号流水线并行化**:选题→写稿/配图/排版并行→风格人审→存草稿(wechat-post 已全链验证,最顺的样板)
2. 批量回归巡检(device_matrix 模式推广到多视图多项目)
3. 多源调研报告(并行精读+汇总,workflow 的 pipeline 原生形态)

## 启动信号(满足其一再立项)

- CC 稳定版把 Workflow / hook 纳入默认能力(不再 opt-in / 灰度)
- 单会话排队成为常态(journal 可证的真实并发压力)
- 容器化路线启动(执行器就位,多 agent 隔离有地基;容器化届时另立 ADR)
- 商业化出现多租户编排需求

## 待观察技术点

- Workflow 在当前 harness 的 opt-in 门槛、并发上限与配额
- hook(`agent.spawn`)生产稳定性——新面,2.1.301 才修首个跳步 bug,需再烤
- 自然语言 → 编排脚本的翻译层怎么做(平台模板库起步,不做通用生成)
- 多 agent 并发的 token 成本归集(接入 usage_context 明细)

## 与现有决策的关系

- 延伸 ADR-004:长驻池 → 池的编排
- 复用 ADR-008(合并窗口/审批卡人闸)与 ADR-009(产物附件镜像)
- 本期零代码改动,纯存档
