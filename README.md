# NodeTime 工作区(monorepo)

这个仓库是 [NodeTime](https://github.com/nodetime) 的主工作区——组织名的 **wx-rot-cc** 仓库实际托管整个 monorepo,项目本体在子目录里。

## 🚀 主项目

**→ [wx-rot-cc/](./wx-rot-cc/)** · 微信里的 Claude Code 数字员工平台

一个微信号 + 一个 Web 控制台,背后是同一个数字员工:双通道对话、/plan 方案审批、技能包生态、模型网关、用量统计。定位、架构与能力总览见 **[wx-rot-cc/README.md](./wx-rot-cc/README.md)**,架构决策见 [wx-rot-cc/docs/adr/](./wx-rot-cc/docs/adr/)(ADR-001 ~ 008)。

## 其余目录

| 目录 | 说明 |
|---|---|
| `wx-rot-cc/` | 主项目(后端 FastAPI + 前端 React,四层架构 + TDD)——**部署脚本、ADR、e2e 实测报告、调研归档均已归入项目内**(`wx-rot-cc/deploy/`、`wx-rot-cc/docs/{adr,e2e,reports}/`) |
| `.claude/skills/` | 仓库级技能:wxrot-deploy(部署指挥层,复用 `wx-rot-cc/deploy/` 脚本 + 架构/runbook/清单三份参考) |

> 2026-11-18 收拢:原根级 `deploy/`、`docs/`、`e2e/`、`reports/` 全部归入 `wx-rot-cc/`,
> 根上只留工作区壳(本 README + LICENSE + 仓库级技能配置)。
