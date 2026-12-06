# deploy/local —— 本地一键启动(开发机 / WSL)

只需要填一个文件:**`models.toml` 里的模型地址和 key**,其余全自动。

```bash
# 仓库根目录
./ogw up                     # 首次:装依赖、生成密钥、构建前端,并生成 models.toml 后停下
vim open-go-work/deploy/local/models.toml   # 填 api_key
./ogw up                     # 起网关 -> 起应用 -> 写入模型 -> 体检,打印访问地址
```

浏览器开 `http://localhost:8300`,默认账号 `admin / admin1234`(种子账号,与线上一致)(在 `apps/server/.env` 托管区以外改)。

## 命令

| 命令 | 作用 |
|---|---|
| `./ogw check` | 只读体检:前置环境与最低版本(见仓库根 README「环境要求」)、docker+compose、端口、容器名、models.toml(未通过退出码 1) |
| `./ogw setup [--rebuild]` | 幂等准备:密钥、应用 `.env` 托管区、`uv sync`、`npm ci`、前端构建、拉镜像 |
| `./ogw up [--dev] [--rebuild]` | setup + check + 起网关栈 + 起应用 + 写入模型 + 体检;`--dev` 另起 vite 热更新(5199) |
| `./ogw models` | 改完 models.toml 后热更新(不重启,网关零重启) |
| `./ogw restart` | 只重启应用(改了 `.env` 或后端代码);设置页「重启服务」也回调它 |
| `./ogw down [--purge]` | 停应用和网关栈;`--purge` 连网关库数据卷一起删 |
| `./ogw status` | 进程 + 容器 + 应用体检 |
| `./ogw logs [app\|gateway\|db\|web]` | 跟日志 |

端口可改:`OGW_LOCAL_APP_PORT`(默认 8300)、`OGW_LOCAL_GW_PORT`(默认 4000)、`OGW_LOCAL_HOST`(默认 0.0.0.0)。

## 架构(与线上 ali-prod 同构)

```
浏览器 ──> FastAPI :8300(uv 直跑,托管 web/dist)
              │  OGW_GATEWAY_MODE=external
              ├─> ogw-litellm :4000(容器,STORE_MODEL_IN_DB=True)──> 上游模型
              │        └─> ogw-gw-pg(postgres:17,网关 DB)
              └─> claude CLI 子进程(ANTHROPIC_BASE_URL 钉死到网关)
```

模型的唯一事实源是应用的 `model_config` 表(2026-12-06 表驱动设计):
`models.toml --(ogw.py 调 /api/models)--> model_config --(GatewaySync /model/new)--> 网关 DB`。
网关的 `litellm.config.yaml` 不放模型,也不含密钥。界面上增改模型同样生效;
但 `./ogw models` 会以 models.toml 为准覆盖同名条目。

## 文件

| 文件 | 说明 | 入库 |
|---|---|---|
| `ogw.py` / `stack_lib.py` | 命令入口 / 纯逻辑(仅标准库) | 是 |
| `compose.yaml` | 网关栈;LiteLLM 镜像按线上 digest 锁定 | 是 |
| `litellm.config.yaml` | 网关配置(无模型、无密钥) | 是 |
| `models.example.toml` | 模型清单模板 | 是 |
| `models.toml` | 你的模型清单(含 key) | 否 |
| `.state/` | `secrets.env`(master key/库密码/管理台 key)、pid、日志 | 否 |

`apps/server/.env` 末尾的「ogw-local 托管区」由 setup 维护;区块外是你的个人配置,
同名键会被注释并标 `[ogw-local 已接管]`。

## 排障

- `./ogw check` 报容器名被占:之前手起过同名容器,`docker rm -f ogw-litellm`。
- 网关起不来:`./ogw logs gateway`。首次启动要跑 prisma 迁移,给到 180s。
- 对话报「模型网关不可用」:`./ogw status` 看网关探针;再 `./ogw models` 重新同步。
- 丢了 `.state/secrets.env`:库密码对不上,`./ogw down --purge` 后重新 `./ogw up`。
- 单测:`cd apps/server && uv run pytest ../../deploy/local/tests -c /dev/null`。
