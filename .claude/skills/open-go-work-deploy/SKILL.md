---
name: open-go-work-deploy
description: Use when deploying, installing, upgrading, releasing, rolling back or migrating open-go-work itself — 新机器装环境、服务器发版、开发机更新、依赖与版本检查(uv / Node.js / Claude Code / Docker)、服务起不来、发版后功能异常、要动线上 open-go-work 服务时。不用于部署用户项目自己的应用。
---

# open-go-work 部署 SOP

本技能是仓库级技能(仓库根 `.claude/skills/open-go-work-deploy/`),随代码一起发布、一起评审。
可执行逻辑只在仓库的 `open-go-work/deploy/` 与仓库根 `./ogw`,本技能只负责指挥与验证。

## 先判断两件事

```bash
# 1. 你在哪:非空 = 你是平台会话(open-go-work 服务拉起的子进程,重启服务会结束你这一轮)
echo "${OGW_PACKS_DIR:-}"
# 2. 仓库根与这台机器归谁管
REPO=$(git -C "${OGW_PACKS_DIR:-.}" rev-parse --show-toplevel)
ls "$REPO/open-go-work/deploy/local/.state/secrets.env"   # 存在 = ./ogw 管理的机器
```

`.state/secrets.env` 不存在、而 `apps/server/.env` 里已配好管理台 key 的机器(如线上),是手工配置的服务器:只用 `deploy/update.py` 发版,不跑 `./ogw up`(会被接管保护拦下)。

## 配套脚本

都用 `python3` 运行(系统 python3 3.8+ 即可,装 uv 之前也能跑),路径相对仓库根。脚本只做编排与核验,真正干活的仍是 `deploy/` 与 `./ogw`。

| 命令 | 用在 | 作用 |
|---|---|---|
| `python3 .claude/skills/open-go-work-deploy/scripts/preflight.py [--server]` | SOP-0 | 依赖与最低版本、Docker、systemd user 与 linger、机器归属,并指出下一步走哪条 SOP |
| `python3 .claude/skills/open-go-work-deploy/scripts/release.py [--yes]` | SOP-2 | 只读预检 + 发版计划;`--yes` 执行:平台会话自动走 systemd 临时任务,服务外前台跑 `update.py` |
| `python3 .claude/skills/open-go-work-deploy/scripts/release.py --rollback <提交> [--yes]` | SOP-5 | 回滚,同样的预检与选路;跨越数据库迁移时提示先问用户 |
| `python3 .claude/skills/open-go-work-deploy/scripts/verify.py [--unit U] [--expect C]` | SOP-2C | 发版日志关键行、`/health`、`/api/build` 指纹、网关、重启后 ERROR 与缺包告警,输出汇报三件套 |

任一 `[FAIL]` 退出码 1。不加 `--yes` 的 `release.py` 全程只读。

## 场景路由

| 场景 | 走哪条 |
|---|---|
| 新机器首次部署(开发机或服务器) | SOP-0 -> SOP-1 |
| 服务器发版,你在服务外(SSH、本机终端) | SOP-0 -> SOP-2A -> SOP-2C |
| 服务器发版,你是平台会话 | SOP-0 -> SOP-2B -> 结束本轮 -> 新一轮 SOP-2C |
| 开发机拉了新代码 | SOP-3 |
| 起不来、发版后异常 | SOP-4,再查本技能目录下 `references/runbook.md` |
| 回滚 | SOP-5 |
| 换机器 | SOP-6 |
| 想懂进程、端口、数据落位 | 本技能目录下 `references/architecture.md` |

## 铁律

1. **重启后必须验证**:`/api/build` 的 commit 等于目标,且 `/health` 返回 200。`systemctl is-active` 不算数。
2. **迁移和重启是一件事**:服务器发版只走 `deploy/update.py`(依赖 -> 构建 -> 迁移 -> 等空闲 -> 重启 -> 验证 -> 功能自检)。
3. **你是平台会话时,不在本轮里重启服务、不直接跑 `deploy/update.py`**:用 SOP-2B 的 systemd 临时任务,启动后立即结束本轮。
4. **需要用户确认的先问**:重启时间窗、删除任何东西、`./ogw up --adopt` 接管、回滚到含数据库迁移之前的版本。
5. **密钥不回显**:比对只比哈希,只报「一致」或「不一致」。
6. 不 `kill -9` 服务主进程,不手改 SQLite 表结构,不在服务器上裸跑 `systemctl --user restart open-go-work`。

## SOP-0 依赖与版本检查(所有 SOP 的第 0 步)

```bash
python3 .claude/skills/open-go-work-deploy/scripts/preflight.py --server   # 开发机去掉 --server
```

./ogw 管理的机器另跑 `./ogw check`,它在版本之外还查端口、容器名、models.toml。在手工配置的服务器(如线上)上跑 `./ogw check`,「容器名」「端口」「models.toml」三项未过是预期的(网关不归 ./ogw 管),只看版本各行。`deploy/deps.py --check` 只看装没装,不看版本。版本清单都来自 `deploy/local/stack_lib.py` 的 `REQUIREMENTS`:

| 依赖 | 最低版本 | 说明 |
|---|---|---|
| uv | 0.11+ | Python 依赖与解释器管理 |
| Python | 3.12+ | 不用装:uv 自动下载;系统 python3 只用来跑部署脚本 |
| Node.js | 24+ | 前端构建、open-workd 节点原生跑 TypeScript 的硬性要求 |
| Claude Code CLI | 2.1+ | 智能体执行核心 |
| Git | 2.0+ | |
| Docker | `docker compose` 可用 | 当前用户无需 sudo 即能跑 `docker info` |

此表是 `REQUIREMENTS` 的派生副本,单测保证二者一致;判断以 `preflight.py` 与 `./ogw check` 的输出为准。

## 安装指导(缺什么装什么)

一键补齐 uv / Node / Claude Code(幂等,Linux):`python3 open-go-work/deploy/deps.py`。装完新开一个登录 shell(`exec bash -l`)再继续。

逐项手装:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh          # uv,装到 ~/.local/bin
nvm install 24                                            # Node.js(先装 nvm:https://github.com/nvm-sh/nvm)
nvm alias default 24                                      # 从旧版本升级时必须,否则新开的 shell 仍是旧 Node
npm install -g @anthropic-ai/claude-code                  # Claude Code;Node 换大版本后要重装
sudo loginctl enable-linger "$USER"                       # 服务器:退出登录不停、开机自启(需 sudo,先问用户)
```

- 升级 Node 大版本不止改 `nvm alias default`:自建 systemd unit 里写死的 node 路径(`Environment=PATH`、绝对路径 `ExecStart`)要一并改 + `daemon-reload` + 重启,步骤与验证见 `references/runbook.md`「升级 Node 大版本」。
- Git:系统包管理器安装 git(macOS 用 `xcode-select --install`)。
- Docker:Linux 用官方脚本 `curl -fsSL https://get.docker.com | sudo sh`,再 `sudo usermod -aG docker "$USER"` 并重新登录;macOS 用 Docker Desktop 或 OrbStack。需要 sudo,先问用户。

## SOP-1 新机器部署

```bash
git clone git@github.com:nodetime/open-go-work.git && cd open-go-work     # 私有库,先配部署钥
./ogw check                        # SOP-0,只剩 models.toml 未过即可继续
./ogw up --supervisor systemd      # 服务器显式指定,拿不到 systemd 会直接报错;开发机用 ./ogw up
#   首次会生成 open-go-work/deploy/local/models.toml 后停下:填好模型的 base_url 与 api_key
./ogw up --supervisor systemd      # 网关 -> 托管启动 -> 写入模型 -> 体检
./ogw status                       # 检查点:运行中、网关探针绿
```

- 浏览器开 `http://<机器>:8300`,种子账号 `admin / admin1234`;公网部署在 `apps/server/.env` 托管区以外改 `OGW_ADMIN_PASSWORD`。
- 管理台「绑定微信」扫码,完成 IM 通道。
- `python3 open-go-work/deploy/bootstrap.py` 等价于「deps 补依赖 + `./ogw up --supervisor systemd`」。
- 服务器上用部署用户直接 SSH 登录再执行;经 `su` / `sudo -i` 切换得到的会话拿不到 systemd user,`--supervisor systemd` 会直接报错。

## SOP-2 服务器发版

### 2A 你在服务外(SSH、本机终端)

```bash
python3 .claude/skills/open-go-work-deploy/scripts/release.py         # 只读预检 + 发版计划
python3 .claude/skills/open-go-work-deploy/scripts/release.py --yes   # 前台跑 deploy/update.py(自带 git pull --ff-only)
```

预检任一项不过(工作区不干净、不在 main、本机领先 GitHub)就停下处理。含数据库迁移或改了 systemd 模板时,脚本会提示。

是否需要发版由三处共同决定:本地 HEAD、GitHub main、线上正在运行的版本(`\/api/build`)。本地与 GitHub 一致不等于不用发版——代码可能已经在磁盘上但服务还跑着旧提交(先手动 `git pull` 再发版、或上次发版中断,都会这样),此时脚本照样发版并说明原因。只有三处一致才报「无需发版」。读不到线上版本(服务未起)时不拦,按需要发版处理。

### 2B 你是平台会话

1. 只读预检:`python3 .claude/skills/open-go-work-deploy/scripts/release.py`(显示在途任务数,其中一个是你自己)。
2. 告诉用户:约 1 分钟后开始,停机约 30 秒,你这一轮会在重启时结束,重启完成后请发「继续发版验证」。**等用户确认。**
3. `python3 .claude/skills/open-go-work-deploy/scripts/release.py --yes`:脚本识别出平台会话,启动 systemd 临时任务(不属于服务,重启后照常跑完;先拉代码再跑新版 `update.py`),打印单元名。
4. 把单元名告诉用户,**立即结束本轮**,不要在本轮里等待或轮询:你这一轮算在途任务,会拖住 `update.py` 的排空等待。

### 2C 发版后核验(重启后的新一轮,或 2A 之后)

```bash
python3 .claude/skills/open-go-work-deploy/scripts/verify.py --unit <2B 打印的单元名>   # 2A 不带 --unit
```

通过标准:`verify.py` 全部 `[PASS]`,即上线确认指向目标 commit、网关一体化确认、`/health` 200、`/api/build` 一致、网关 running、重启后无 ERROR。功能自检里的告警逐条报告。另实测一条消息与一次 `oss-share` 分享。

## SOP-3 开发机拉了新代码

```bash
cd "$REPO" && git pull --ff-only && ./ogw up      # 幂等:同步依赖、构建、重启、对账模型
./ogw up --dev                                    # 改前端时另起 vite 热更新(5199)
```

## SOP-4 体检排障

- `./ogw status`(./ogw 管理的机器)或 `python3 open-go-work/deploy/doctor.py`(服务器,12 项只读);两者都只看在不在,版本看 `preflight.py` 或 `./ogw check`。
- 日志:`./ogw logs app` / `./ogw logs gateway`;服务器 `journalctl --user -u open-go-work -n 100 --no-pager -o cat`。
- 再按症状查本技能目录下 `references/runbook.md`。

## SOP-5 回滚

- 服务器(平台会话与服务外通用):
  ```bash
  python3 .claude/skills/open-go-work-deploy/scripts/release.py --rollback <目标提交>         # 只读预检
  python3 .claude/skills/open-go-work-deploy/scripts/release.py --rollback <目标提交> --yes   # 先取得用户确认
  ```
  平台会话同 2B:启动后立即结束本轮,重启后用 `verify.py --unit <单元名> --expect <目标提交>` 核验。
- 预检提示「跨越数据库迁移」时先停下问用户:迁移只前滚,降级要人工评估。
- checkout 会用目标版本的入库文件覆盖同路径的被忽略目录(如曾移出仓库、仍被授权的技能包),执行前先复制备份。
- 开发机:`git checkout <目标提交> && ./ogw up`。

## SOP-6 换机器

旧机停服务后拷这些到新机同路径,新机按 SOP-1 装好后再启动:

| 内容 | 位置 |
|---|---|
| 主库、项目工作区、iLink 登录凭据 | `apps/server/data/` 整目录 |
| 凭证中心、审批桥、Playwright 设置、技能备份记录 | `~/.config/open-go-work/` |
| OSS 配置 | `~/.config/oss-share/env` |
| CC 会话转录(会话续接依赖它) | `~/.claude/projects/` |
| 个人配置 | `apps/server/.env` 托管区以外的行 |
| ./ogw 管理的机器另拷 | `deploy/local/.state/`、`deploy/local/models.toml`(网关库不用拷,`./ogw up` 会重建并重新同步模型) |

## 汇报格式

上线确认三件套:目标 commit -> 重启时刻(北京时间)-> build 指纹 + health 实测。缺一件只能报「未验证」。

## 常见错误

| 错误 | 后果 | 正确做法 |
|---|---|---|
| 平台会话里直接跑 `update.py` 或重启服务 | 自己被杀,发版半途而废 | SOP-2B,`release.py --yes` 自动走临时任务 |
| 手抄临时任务命令、手改回滚脚本 | 抄错一行就半途失败,或把危险字符串带进脚本 | 用 `release.py`(模板只在脚本里维护,回滚目标有格式校验) |
| 服务器用默认 auto 托管,而当前登录拿不到 systemd user | 静默退成后台进程,重启机器后不自起 | 服务器显式 `--supervisor systemd` |
| 刚装完 nvm 就在同一个 shell 继续 | `npm`、`claude` 找不到 node | 新开登录 shell(`./ogw` 自己已补全 PATH) |
| 用 `deps.py --check` 或 `doctor.py` 判断版本 | 版本过低也显示通过 | `preflight.py` 或 `./ogw check` |
| 改了 systemd 模板只跑 `update.py` | `update.py` 不重写 unit,改动不生效 | ./ogw 管理的机器跑 `./ogw up`;手工配置的服务器人工改 unit |
| 在手工配置的服务器上跑 `./ogw up` | 被接管保护拦下;加 `--adopt` 会改写管理台 key 与网关配置 | 用 `update.py`,不加 `--adopt` |

## 变动性(本技能哪些会变、怎么跟)

| 层级 | 内容 | 单一来源 | 何时会变 | 怎么保持同步 |
|---|---|---|---|---|
| 稳定 | 铁律、SOP 骨架、汇报三件套 | 本文件 | 发版机制重构 | 人工评审 |
| 半稳定 | `./ogw` 子命令、`deploy/*.py` 入口 | `deploy/local/ogw.py`、`deploy/` | 部署脚本改命令或改名 | 单测:本技能引用的脚本与子命令必须存在 |
| 半稳定 | unit 名 `open-go-work`、端口 8300 / 4000、内置插件 `packs/platform` | `supervisor.UNIT_NAME`、`shell.APP_PORT` / `ogw.GW_PORT`、`claude_runner.PLATFORM_PACKS` | 改名、改端口、拆合插件 | 单测:本技能里的名字、端口、插件路径必须与代码一致。改 unit 名还要逐台迁移已装的 unit(人工,单测管不到) |
| 半稳定 | 配套脚本 `scripts/*.py` 的依赖:`stack_lib` / `shell` / `supervisor` 的常量,`update.py` 输出的关键字,接口 `/health`、`/api/build`、`/api/im-busy`、`/api/models` | `deploy/local/`、`deploy/update.py`、服务路由 | 这些改名或改格式 | 单测:脚本纯逻辑、Python 3.8 语法、`verify.py` 依赖的关键字必须仍在 `update.py` 里 |
| 易变 | 最低版本与安装命令 | `deploy/local/stack_lib.py` 的 `REQUIREMENTS` | 依赖升级 | 单测:本技能版本表、根 README、`deploy/deps.py` 的 nvm 大版本、CI 的 `node-version` 都必须与之一致 |
| 易变 | 网关镜像 digest | `deploy/local/compose.yaml` | 升级网关 | 本技能不抄写,现查 |
| 易变 | 以 root 运行时 CC 放行 bypassPermissions 的条件(现为 `IS_SANDBOX=1`) | `claude_runner._ROOT_SANDBOX_ENV` | CC 升级改判定 | 单测:本技能写的变量与启动日志必须与代码一致;CC 侧判定按 runbook 现查 |
| 易变 | 某台机器的事实:仓库路径、node 目录、unit 覆盖配置(线上曾把优雅关停改为 10 秒)、网关是否手工编排 | 那台机器的现场 | 随时 | 本技能不写死,命令里现场探测;执行前用 `systemctl --user cat open-go-work`、`docker ps` 核对 |

规则:改了上表任何「单一来源」,在同一个提交里更新本技能;标了单测的行由 `deploy/local/tests/` 下的 `test_deploy_skill.py` 与 `test_skill_scripts.py` 兜底,其余靠评审。本技能只此一份,就在仓库根 `.claude/skills/open-go-work-deploy/`。最后核实:2026-12-08。
