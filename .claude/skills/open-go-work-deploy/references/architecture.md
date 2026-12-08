# 单机拓扑(open-go-work)

## 进程树

```
systemd --user
├── open-go-work.service(uv run uvicorn,FastAPI 单进程,端口 8300;单实例假设,永不起第二个)
│   ├── Bridge 线程(iLink SDK 长轮询:微信收发)
│   ├── SenderLanes(每个联系人一条 FIFO 协程道)+ MessageAggregator(合并窗)
│   ├── CC 长驻池:claude CLI 子进程(cwd = 项目工作区,--plugin-dir 挂授权包 + 平台包)
│   └── APScheduler(定时任务)
└── ogw-release-*(发版临时任务,systemd-run 起,跑完即回收)

docker(网关栈,和服务分开托管)
├── ogw-litellm(LiteLLM,STORE_MODEL_IN_DB=True,仅回环 4000)
└── 网关库 PostgreSQL(./ogw 机器叫 ogw-gw-pg;手工配置的服务器以 docker ps 为准)
```

CC 子进程环境由服务注入:`PATH` 前置 `apps/server/bin`(`oss-share` 等平台命令)、`OGW_PYTHON`(服务解释器)、`OGW_SKILL_PYTHON`(技能脚本解释器)、`OGW_PACKS_DIR`(内置插件根)。模型请求经 `--settings` 钉死到网关,不直连上游。

## 端口

| 端口 | 用途 |
|---|---|
| 8300 | 服务唯一端口:API + 前端静态(自动托管 `apps/web/dist`) |
| 4000 | LiteLLM 网关(仅回环) |
| 5199 | 开发机 vite 热更新(`./ogw up --dev`) |

## 数据落位(全部不入 git)

| 路径 | 内容 |
|---|---|
| `apps/server/data/open-go-work.db` | 主库:消息流水、轮次事件、项目、会话、方案、审批、模型目录(网关模型的唯一事实源) |
| `apps/server/data/creds.json` | iLink 登录凭据(丢了 = 重新扫码) |
| `apps/server/data/work/pN/` | 项目工作区(uploads / deliver / tmp / repos) |
| `apps/server/.env` | 服务配置;./ogw 机器末尾有托管区 |
| `apps/server/packs/` | 技能包根:内置包白名单入库,其余是用户自建包(运行时数据) |
| `~/.config/open-go-work/` | 凭证中心、审批桥配置、Playwright 设置 `pw.json`、技能备份记录 |
| `~/.config/oss-share/env` | OSS 唯一配置(设置页 OSS 卡片写入) |
| `~/.claude/projects/` | CC 会话转录(会话续接依赖) |
| `deploy/local/.state/` | ./ogw 机器的密钥、托管方式、pid、日志 |

## systemd 要点

- unit 名固定 `open-go-work`;模板唯一来源 `open-go-work/deploy/systemd/open-go-work.service`,由 `./ogw up` 实例化。
- `PATH` 必须显式包含 uv、node、claude、docker、git 的实际目录(干净环境找不到 nvm 下的 node 与 claude);`./ogw up` 按工具位置生成。
- 优雅关停时长看 unit 的 `--timeout-graceful-shutdown`(模板 120 秒;线上曾用覆盖配置改为 10 秒)。`update.py` 重启前会先等在途任务排空。
- 手工配置的服务器可能有覆盖配置:`systemctl --user cat open-go-work` 看实际生效的 ExecStart。
- 开机自启需要 linger:`loginctl show-user "$USER" --property=Linger`。
- 日志:`journalctl --user -u open-go-work -f`;发版任务 `journalctl --user -u 'ogw-release-*'`。
