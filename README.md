# NodeTime 工作区(monorepo)

这个仓库是 [NodeTime](https://github.com/nodetime) 的主工作区——组织名的 **open-go-work** 仓库实际托管整个 monorepo,项目本体在子目录里。

## 🚀 主项目

**→ [open-go-work/](./open-go-work/)** · Cloud Agents 云端工作台

> **open · go · work = 工作开放**——以开放的态度容纳工作,迎接未来。

IM(微信 iLink 已通,飞书/钉钉在路)+ Web 工作台,背后是同一群云端智能体:双通道对话、/plan 方案审批、技能包生态、模型网关、用量统计。完整能力总览与架构见 **[open-go-work/README.md](./open-go-work/README.md)**,决策记录见 [open-go-work/docs/adr/](./open-go-work/docs/adr/)(ADR-001 ~ 008)。

## 环境要求

仓库根目录执行 `./ogw check` 会按下表逐项检查:缺哪项、版本不够,直接给出安装命令。
检查清单与本表同源(`open-go-work/deploy/local/stack_lib.py` 的 `REQUIREMENTS`),有单测保证两边不漂移。

| 依赖 | 最低版本 | 用途 |
|---|---|---|
| uv | 0.11+ | Python 依赖与解释器管理 |
| Python | 3.12+ | 服务运行时。**无需手动安装**:由 uv 自动下载;机器上已有 3.12+ 会直接复用 |
| Node.js | 24+ | 前端构建、open-workd 节点、Claude Code 运行时(节点原生跑 TypeScript 的硬性要求) |
| Claude Code CLI | 2.1+ | 智能体执行核心 |
| Git | 2.0+ | 项目导入与 git 操作 |
| Docker(含 Compose v2) | `docker compose` 可用 | 模型网关:LiteLLM + PostgreSQL 两个容器 |

支持平台:Linux(x86_64 / arm64)、macOS(Apple Silicon / Intel);Windows 请用 WSL2。
已实机验证:Ubuntu 24.04(含 WSL2)x86_64。macOS 按设计支持(网关镜像含 arm64),尚未实机验证。

```bash
# uv(装完重开终端)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Node.js 24(推荐用 nvm 管理:https://github.com/nvm-sh/nvm)
nvm install 24

# Claude Code CLI
npm install -g @anthropic-ai/claude-code
```

- Git:系统包管理器安装 git(macOS 执行 `xcode-select --install` 即自带)。
- Docker:Linux 装 Docker Engine,确保当前用户能直接执行 `docker`;macOS 用 Docker Desktop 或 OrbStack;WSL2 用 Docker Desktop 的 WSL 集成。

**可选依赖**(按需,不影响启动):

| 功能 | 需要什么 | 怎么配 |
|---|---|---|
| 浏览器自动化 / one-take 演示视频 | 系统 python3 与 pip、playwright、edge-tts、ffmpeg、中文字体 | 设置页「浏览器自动化 · Playwright」一键补齐:缺 pip 自动补装(免 sudo),ffmpeg 与字体按平台走 brew / apt-get / dnf |
| 文件分享(阿里云 OSS) | OSS bucket + AccessKey | 依赖随项目安装;设置页 OSS 卡片填 AK/SK/bucket/endpoint |
| 项目站点发布 | systemd user 实例(Linux) | WSL 需在 `/etc/wsl.conf` 的 `[boot]` 段设 `systemd=true` |
| 微信通道 | 微信 iLink 机器人账号 | 管理台「绑定微信」扫码 |

## 快速开始(本地一键)

```bash
git clone git@github.com:nodetime/open-go-work.git && cd open-go-work
./ogw check     # 体检前置环境
./ogw up        # 首次:装依赖、生成密钥、构建前端,生成模型清单后停下
# 编辑 open-go-work/deploy/local/models.toml,填模型的 base_url 与 api_key
./ogw up        # 起网关与服务、写入模型、体检,打印访问地址
```

浏览器打开 `http://localhost:8300`,种子账号 `admin / admin1234`(公网部署务必在 `open-go-work/apps/server/.env` 里改掉)。
开发机与服务器是同一套:机器有 systemd 时自动装成 user 服务 `open-go-work`(开机自启、崩溃自拉),
服务器上再执行一次 `sudo loginctl enable-linger <用户>`,否则退出登录服务即停;没有 systemd 时以后台进程运行。
其余命令(`models` / `restart` / `down` / `status` / `logs`)见 [open-go-work/deploy/local/](./open-go-work/deploy/local/);
服务器发版(带验证关卡)与体检见 [open-go-work/deploy/](./open-go-work/deploy/)。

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
| `ogw` | 本地一键启动入口(真身 `open-go-work/deploy/local/`,前置环境见上文「环境要求」) |
| `.claude/skills/` | 仓库级技能 open-go-work-deploy:部署 SOP(依赖与版本检查、安装指导、新机部署、发版、回滚、换机器、排障),附变动性说明 |

> 2026-11-18 收拢:原根级 `deploy/`、`docs/`、`e2e/`、`reports/` 全部归入 `open-go-work/`,
> 根上只留工作区壳(本 README + LICENSE + 仓库级技能配置)。
