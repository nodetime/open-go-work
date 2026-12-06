---
name: open-go-work-deploy
description: open-go-work 单机部署/升级/体检/排障。触发:部署 open-go-work、新机安装、升级服务、发版、服务起不来、迁移机器、体检。脚本单一来源在 open-go-work/deploy/,本技能负责指挥与验证。
---

# open-go-work 部署技能

## 决策树(按诉求路由)

**第 0 步(任何动作前)**:`python3 open-go-work/deploy/deps.py` —— 依赖检查,**缺什么直接装什么**
(python3 ≥3.12 / uv / node 22 / claude CLI,幂等可重复;`--check` 只报告不装)。
不要把「缺依赖」当结论报给用户——装完再继续。
(脚本 2026-11-18 自仓库根迁入项目:现居 `open-go-work/deploy/`,仓库根执行。)

| 诉求 | 动作 |
|---|---|
| 裸新机首次部署 | 第 0 步依赖 → 填 `open-go-work/deploy/local/models.toml` → 仓库根 `./ogw up`(有 systemd 即装成 user 服务;`bootstrap.py` 为等价兼容入口,`--dry-run` 只体检) |
| 改了代码要发版 | `PATH="$HOME/.local/bin:$PATH" python3 open-go-work/deploy/update.py`(含验证关卡,失败自动吐 journal 尾部;PATH 补 uv) |
| 服务异常/起不来 | `python3 open-go-work/deploy/doctor.py` 定位 → 对照 references/runbook.md |
| 迁移机器 | references/checklist.md 的「迁移」段:数据目录 + creds + unit 三件套 |
| 想懂这套系统 | references/architecture.md(进程树/端口/数据流) |

**可执行逻辑只在 `open-go-work/deploy/`,改脚本去那里改,本目录永不复制脚本**。

## 铁律(执行时逐条自检,一条都不许省)

1. **restart 后必须验证**:`/api/build` 的 commit == 目标 commit 且 `/health` 通——
   `systemctl --user is-active` 显示 active **不算数**(旧进程也可能 active)。
2. **CC 是服务子进程**:restart 会杀在途任务(优雅关停 120s 排干窗口)。
   发版前确认没有在途轮,或告知用户会被标「⏹ 已中断」。
3. **`.env` 托管区由 `./ogw` 维护**(网关/管理台 key/重启方式),个人配置写区块外;
   全量键参考 `deploy/env.example`。真实密钥永不回显、永不写进任何会推送到第三方的产出;
   `data/` 整目录不入 git。
4. **诊断不猜**:先 doctor 的 12 项客观数据,再 runbook 对照,最后才动配置。
5. **带 DB schema 的改动(动了 ORM/migrations/)发版只走 `open-go-work/deploy/update.py`**:
   它在 build 与 restart 之间固化了 `alembic upgrade head`。手动 systemctl
   restart 会把「新代码要新列、旧库没有」直接推上线——2026-10-17 实案:
   e011 加 trace_id 列后手动 restart,turn_event 全链炸、turns 视图空 3 分钟。
   **迁移和重启是一件事,不是两件事。**

## 验证话术(向用户汇报时)

上线确认三件套:目标 commit → 重启时刻 → build 指纹 + health 实测。
缺任何一件都只能报「未验证」,不许说「应该好了」。
