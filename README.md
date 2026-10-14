# NodeTime 工作区(monorepo)

这个仓库是 [NodeTime](https://github.com/nodetime) 的主工作区——组织名的 **wx-rot-cc** 仓库实际托管整个 monorepo,项目本体在子目录里。

## 🚀 主项目

**→ [wx-rot-cc/](./wx-rot-cc/)** · 微信里的 Claude Code 数字员工平台

一个微信号 + 一个 Web 控制台,背后是同一个数字员工:双通道对话、/plan 方案审批、技能包生态、模型网关、用量统计。定位、架构与能力总览见 **[wx-rot-cc/README.md](./wx-rot-cc/README.md)**,架构决策见 [wx-rot-cc/docs/adr/](./wx-rot-cc/docs/adr/)(ADR-001 ~ 008)。

## 其余目录

| 目录 | 说明 |
|---|---|
| `deploy/` | 单机部署资产(唯一事实来源):deps / bootstrap / update / doctor 脚本(Python 标准库)+ unit 模板 + env 样例 |
| `e2e/` | 项目一级端到端自测报告(发版后真实通道实测留档;无 build 指纹的报告无效) |
| `.claude/skills/` | 仓库级技能:wxrot-deploy(部署指挥层,复用 deploy/ 脚本 + 架构/runbook/清单三份参考) |
| `docs/` | 技术调研笔记(一题一文件,`YYYY-MM-DD-主题.md`:背景 → 候选对比 → 实验记录 → 结论) |
| `reports/` | 调研报告归档 |
| `wx-rot-cc/` | 主项目(后端 FastAPI + 前端 React,四层架构 + TDD) |
