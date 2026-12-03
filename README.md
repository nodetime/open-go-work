# NodeTime 工作区(monorepo)

这个仓库是 [NodeTime](https://github.com/nodetime) 的主工作区——组织名的 **open-go-work** 仓库实际托管整个 monorepo,项目本体在子目录里。

## 🚀 主项目

**→ [open-go-work/](./open-go-work/)** · Cloud Agents 云端工作台

> **open · go · work = 工作开放**——以开放的态度容纳工作,迎接未来。

IM(微信 iLink 已通,飞书/钉钉在路)+ Web 工作台,背后是同一群云端智能体:双通道对话、/plan 方案审批、技能包生态、模型网关、用量统计。完整能力总览与架构见 **[open-go-work/README.md](./open-go-work/README.md)**,决策记录见 [open-go-work/docs/adr/](./open-go-work/docs/adr/)(ADR-001 ~ 008)。

### 对标:企业级 Agent Runtime(如实盘点)

> 标尺:「Agent 运行 30 分钟以上复杂任务,支持 MCP/Skills、长期记忆、任务中断恢复、用户权限隔离,并能量化不同模型与 Harness 的效果」

| 维度 | 状态 | 已上线 | 缺口 |
|---|---|---|---|
| 30 分钟+长任务 | ✅ | 4h 兜底 · 心跳汇报 · CC 长驻池 · 忙时排队 | — |
| MCP / Skills | ✅ | 技能包四分结构 · 三态路由 · 热审批 MCP · GenUI 卡片 | — |
| 任务中断恢复 | ✅ | 重启三保险 · 消息回滚 · 平台派会话 id | — |
| 长期记忆 | ◐ | 工作区 · transcript · turn_event+TraceID | 跨会话记忆沉淀 |
| 用户权限隔离 | ◐ | 每 sender 独立工作区 · 审批闸 | 多租户硬隔离 |
| Benchmark 量化 | ◐ | probe · 用量 · 轮级追踪 | 标准任务集跑分 |
| 容器化执行面 | ○ | 方案定稿(每租户 compose) | 未启动——补齐上面三块 ◐ 的公共地基 |

逐维明细(证据与机制)见产品 README 的「对标」章节。

## 其余目录

| 目录 | 说明 |
|---|---|
| `open-go-work/` | 主项目(后端 FastAPI + 前端 React,四层架构 + TDD)——**部署脚本、ADR、e2e 实测报告、调研归档均已归入项目内**(`open-go-work/deploy/`、`open-go-work/docs/{adr,e2e,reports}/`) |
| `.claude/skills/` | 仓库级技能:open-go-work-deploy(部署指挥层,复用 `open-go-work/deploy/` 脚本 + 架构/runbook/清单三份参考) |

> 2026-11-18 收拢:原根级 `deploy/`、`docs/`、`e2e/`、`reports/` 全部归入 `open-go-work/`,
> 根上只留工作区壳(本 README + LICENSE + 仓库级技能配置)。
