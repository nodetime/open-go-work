# deploy/local —— 一键部署与启停(开发机 / 服务器同一套)

只需要填一个文件:**`models.toml` 里的模型地址和 key**,其余全自动。前置环境见仓库根 README「环境要求」。

```bash
# 仓库根目录
./ogw up                     # 首次:装依赖、生成密钥、构建前端,并生成 models.toml 后停下
vim open-go-work/deploy/local/models.toml   # 填 api_key
./ogw up                     # 起网关 -> 托管启动服务 -> 写入模型 -> 体检,打印访问地址
```

浏览器开 `http://localhost:8300`,种子账号 `admin / admin1234`(在 `apps/server/.env` 托管区以外改)。

## 命令

| 命令 | 作用 |
|---|---|
| `./ogw check` | 只读体检:前置环境与最低版本(见仓库根 README「环境要求」)、docker+compose、端口、容器名、models.toml(未通过退出码 1) |
| `./ogw setup [--rebuild] [--supervisor X]` | 幂等准备:密钥、应用 `.env` 托管区、`uv sync`、`npm ci`、前端构建、缺镜像才拉 |
| `./ogw up [--dev] [--rebuild] [--supervisor X]` | setup + check + 起网关栈 + 托管启动服务 + 写入模型 + 体检;`--dev` 另起 vite 热更新(5199) |
| `./ogw models` | 改完 models.toml 后热更新(不重启,网关零重启) |
| `./ogw restart` | 只重启服务(改了 `.env` 或后端代码) |
| `./ogw down [--purge]` | 停服务和网关栈;`--purge` 连网关库数据卷一起删 |
| `./ogw status` | 托管方式 + 运行状态 + 容器 + 服务体检 |
| `./ogw logs [app\|gateway\|db\|web]` | 跟日志(systemd 形态下 app 走 journalctl) |

端口可改:`OGW_LOCAL_APP_PORT`(默认 8300)、`OGW_LOCAL_GW_PORT`(默认 4000)、`OGW_LOCAL_HOST`(默认 0.0.0.0)。

## 托管方式(`--supervisor`,默认 auto)

| 方式 | 何时选中 | 特性 |
|---|---|---|
| `systemd` | 有 systemd user 实例(服务器、开了 systemd 的 WSL) | 装成 user 服务 `open-go-work`:开机自启、崩溃 3s 自拉、日志进 journal;设置页「重启服务」走 systemd-run |
| `process` | 没有 systemd(容器、未开 systemd 的 WSL) | 后台进程 + pid 文件,不随开机自启;设置页「重启服务」回调 `./ogw restart` |

- 切换方式时会先停旧形态,再起新形态(不会两份抢端口)。
- 服务器用 systemd 时开启 linger,否则退出登录服务即停、开机不自启:`sudo loginctl enable-linger <用户>`(`./ogw up` 检测到未开会提示)。
- unit 名与模板(`deploy/systemd/open-go-work.service`)和 `deploy/update.py`、`deploy/doctor.py` 共用:经 `./ogw` 装的服务器可直接用 `update.py` 发版。

## 架构(与线上 ali-prod 同构)

```
浏览器 ──> FastAPI :8300(systemd user 服务 / 后台进程;托管 web/dist)
              │  OGW_GATEWAY_MODE=external
              ├─> ogw-litellm :4000(容器,STORE_MODEL_IN_DB=True)──> 上游模型
              │        └─> ogw-gw-pg(postgres:17,网关 DB)
              └─> claude CLI 子进程(ANTHROPIC_BASE_URL 钉死到网关;
                  内置插件 oss-share / one-take / zhihu-read 常驻挂载)
```

模型的唯一事实源是服务的 `model_config` 表(2026-12-06 表驱动设计):
`models.toml --(ogw 调 /api/models)--> model_config --(GatewaySync /model/new)--> 网关 DB`。
网关的 `litellm.config.yaml` 不放模型,也不含密钥。界面上增改模型同样生效;
但 `./ogw models` 会以 models.toml 为准覆盖同名条目。

## 文件

| 文件 | 说明 | 入库 |
|---|---|---|
| `ogw.py` | 命令编排(仓库根 `./ogw` 经 uv 提供的 Python 3.12 运行它) | 是 |
| `supervisor.py` | 托管策略映射:systemd / process | 是 |
| `stack_lib.py` | 纯逻辑:模型清单、密钥、.env 托管区、前置环境清单、unit 渲染(带单测) | 是 |
| `shell.py` | 路径常量、统一输出、子进程与探测小工具 | 是 |
| `compose.yaml` | 网关栈;LiteLLM 镜像按线上 digest 锁定(含 amd64/arm64) | 是 |
| `litellm.config.yaml` | 网关配置(无模型、无密钥) | 是 |
| `models.example.toml` | 模型清单模板 | 是 |
| `models.toml` | 你的模型清单(含 key) | 否 |
| `.state/` | `secrets.env`(master key/库密码/管理台 key)、托管方式、pid、日志 | 否 |

`apps/server/.env` 末尾的「ogw-local 托管区」由 setup 维护;区块外是你的个人配置,
同名键会被注释并标 `[ogw-local 已接管]`。

## 排障

- `./ogw check` 报容器名被占:之前手起过同名容器,`docker rm -f ogw-litellm`。
- 网关起不来:`./ogw logs gateway`。首次启动要跑 prisma 迁移,给到 180s。
- 对话报「模型网关不可用」:`./ogw status` 看网关探针;再 `./ogw models` 重新同步。
- 丢了 `.state/secrets.env`:库密码对不上,`./ogw down --purge` 后重新 `./ogw up`。
- 单测:`cd apps/server && uv run pytest ../../deploy/local/tests -c /dev/null`。
