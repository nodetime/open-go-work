# deploy/ —— open-go-work 单机部署资产(唯一事实来源)

> 全部脚本 **Python 标准库实现**:裸机有 python3 即可跑,无 shell 方言依赖。
> 部署技能(完整 SOP、依赖与版本检查、安装指导)在仓库根 `.claude/skills/open-go-work-deploy/`;它只指挥,可执行逻辑只在本目录与仓库根 `./ogw`。

> **2026-12-07 部署合并**:开发机与服务器只有一套安装/启停入口——仓库根 `./ogw`(本体在 [local/](local/))。
> 有 systemd user 实例即装成服务(开机自启、崩溃自拉),否则后台进程;网关栈、模型写入一并完成。

## 命令

**第 0 步(前置,可选)**:`python3 deploy/deps.py` —— 缺 uv/node/claude 时自动安装(幂等;`--check` 只报告)。
前置环境与最低版本见仓库根 README「环境要求」。

| 场景 | 命令 |
|---|---|
| 新机部署(开发机 / 服务器) | 仓库根 `./ogw up`(只需先填 `deploy/local/models.toml`);`python3 deploy/bootstrap.py` 为兼容入口,等价于 deps + `./ogw up --supervisor systemd` |
| 发版升级(服务器) | `python3 deploy/update.py`(含验证关卡:指纹+health,失败自动吐 journal;与 `./ogw` 装的 systemd 形态完全兼容) |
| 改了代码(开发机) | `git pull && ./ogw up`(幂等:同步依赖、构建、重启、对账模型) |
| 体检排障 | `./ogw status`;服务器另有 `python3 deploy/doctor.py`(12 项,只读零副作用) |

## 目录

```
deploy/
├── local/                  # ./ogw 本体:网关栈 compose、托管策略(systemd/process)、模型清单、体检
├── deps.py                 # 依赖前置:检查+自动安装(uv/node/claude CLI)
├── bootstrap.py            # 兼容入口:deps + ./ogw up --supervisor systemd
├── update.py               # 升级:pull → sync → build → 迁移 → restart → 验证(is-active 不算数)
├── doctor.py               # 体检:python/uv/node/claude/venv/env/unit/服务/端口/health/指纹/数据/凭据
├── _common.py              # 公共库(仅标准库)
├── env.example             # 全量配置键样例(31 键;真实 .env 永不入 git)
├── systemd/open-go-work.service  # unit 模板唯一来源(占位符 {{SERVER_DIR}}/{{UV_BIN}}/{{PATH}}/{{HOST}}/{{PORT}}/{{HOME}})
└── nginx.conf              # 反代模板(独立 nginx 部署用;默认 server 托管无需它)
```

## 前置

- 前置环境与最低版本:仓库根 README「环境要求」(`./ogw check` 逐项校验)
- 服务器:用 systemd 托管时开启 linger,否则退出登录服务即停、开机不自启:`sudo loginctl enable-linger <用户>`
- 私有仓库克隆凭证(部署钥)
