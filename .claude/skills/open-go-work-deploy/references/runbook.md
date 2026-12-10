# 故障排查手册

按症状找条目。先拿客观数据:`./ogw status`(./ogw 机器)或 `python3 open-go-work/deploy/doctor.py`(服务器),再对照。

## 服务起不来 / 起了就挂

```bash
journalctl --user -u open-go-work -n 80 --no-pager -o cat
systemctl --user cat open-go-work        # 实际生效的 ExecStart 与 PATH(含覆盖配置)
```

- `claude: command not found` 或 CC 任务全挂:unit 的 PATH 缺 node / claude 所在目录。./ogw 机器重跑 `./ogw up` 重新生成 unit;手工配置的服务器人工补 PATH 后 `systemctl --user daemon-reload`。
- `uv: command not found`:unit 里 uv 的绝对路径失效(uv 换了位置),同上处理。
- 端口 8300 被占:`ss -ltnp | grep 8300`;旧进程还在优雅关停,等它走完,不要 `kill -9`。

## 重启后界面像没更新,但服务 active

is-active 不算数。看带管理台 key 的 `/api/build`,commit 不等于目标 = 起的还是旧代码(ExecStart 指错目录、没 daemon-reload、没拉到代码)。

## 对话报「模型网关不可用」

- `./ogw status` 看网关探针;`docker ps` 看 `ogw-litellm` 是否在跑;`./ogw logs gateway`。
- 网关刚起来但服务启动时探测失败(常见于机器重启:服务可能比网关容器先起来,启动时只探测约 10 秒、之后不再重试):设置页模型页「同步」,或带 key 调 `POST /api/gateway/start`。
- 模型 404:模型别名必须和网关里的一致;`./ogw models` 以 models.toml 为准重新同步。

## 对话报「claude 退出码 1 … cannot be used with root/sudo privileges」

服务以 root 运行时,CC 拒绝 bypassPermissions,除非子进程环境带 `IS_SANDBOX=1`。平台在 `claude_runner.py` 拉起 CC 的唯一入口(`_spawn`)统一注入,服务启动日志会有一行「服务以 root 运行:claude 子进程注入 …」。

- 没有这行日志:跑的还是旧代码,按「重启后界面像没更新」一节核对 `/api/build`。
- 有这行日志仍报错:CC 升级改了判定条件。在 CC 可执行文件里搜 `isRootOutsideDeliberateSandbox` 看新条件,改 `claude_runner._ROOT_SANDBOX_ENV`;改不动就换非 root 用户部署。
- 同一条报错里的「no stdin data received in 3s」是旧版 one-shot 没关 stdin 的附带警告,新版已修。

## 设置页 OSS「脚本缺失」或分享失败

- 脚本随仓库在 `apps/server/packs/platform/skills/oss-share/scripts/oss-share.py`;缺了说明仓库不完整或包结构改了没同步 `oss_admin.OSS_SHARE_SCRIPT`。
- 依赖 `oss2`、`markdown` 是服务依赖:`cd open-go-work/apps/server && uv sync` 后重启。
- 配置只认 `~/.config/oss-share/env`;设置页 OSS 卡片「测通路」给出具体报错。

## 日志出现「技能包目录缺失,本次跳过」

项目授权了某个技能包,但 `apps/server/packs/<名>` 不在(被删、迁移漏拷、拉代码删掉了改为不入库的包)。从备份放回该目录,或在管理台撤销该项目对它的授权。该包缺失期间对应能力不可用,其余正常。

## 设置页 Playwright「一键补齐」失败

- 缺 pip 会自动自举(ensurepip,不行再用 get-pip.py),仍失败时按提示手装:`sudo apt-get install -y python3-pip`。
- ffmpeg、中文字体需要系统包管理器;非 root 且 sudo 要密码时只能按提示手动执行。

## 发版后时间线全空、日志报 no such column

- 根因:代码带了新的数据库迁移,但库没升级(只重启了没走 `update.py`)。
- 处理:`cd open-go-work/apps/server && uv run alembic upgrade head`,SQLite 加列即时生效。
- 预防:服务器发版只走 `deploy/update.py`。

## 微信收不到回复

1. 体检里「微信通道」是否 running;`apps/server/data/creds.json` 丢了 = 掉线,管理台重新扫码绑定。
2. 消息进了没回:看 `/api/messages` 流水与 `/api/im-busy`;某轮卡住或 CC 池满时,先问用户再处理。

## 升级 Node 大版本(终端是新的、服务还是旧的)

nvm 只管交互式 shell;systemd unit 里写死的是 node 绝对路径,不改则服务与它拉起的 CC 子进程仍跑旧 Node。三处一起动,顺序如下:

1. **新版本下装齐全局包**(nvm 各版本目录隔离):`nvm install <新>` 后对照旧版本 `npm ls -g --depth=0` 补装;claude-code 换大版本必须重装。pnpm 的全局包/store 在 `~/.local/share/pnpm`,跨 Node 版本共享,无需迁移。
2. `nvm alias default <新>`(只管交互式终端)。
3. **逐个改本机自建 unit 里写死的 node 路径**:`systemctl --user cat <unit>` 现场核对——open-go-work 只有 `Environment=PATH` 一处;带绝对路径 `ExecStart` 的自建 unit(如本机 open-websearch 搜索 MCP)有 PATH+ExecStart 两处。改完 `systemctl --user daemon-reload` 再逐个重启。

验证看生效值,别信 is-active:

- unit 主进程:`tr '\0' '\n' < /proc/$(systemctl --user show <unit> -p MainPID --value)/environ | grep ^PATH=`
- 重启后新拉起的 CC 子进程:`readlink /proc/<pid>/exe`(应指向新版本 node_modules 下的 claude-code)
- `/health` 200;前端在新 Node 下 `npm run build` 实跑一遍。

回退 = 三处反向改回(unit 改完同样要 daemon-reload + 重启)。

> 实践记录:线上 2026-12-11 从 22.23.2 升 24.24.0,上述三处(open-websearch 两处)全改、全验证通过;新 shell 的 `nvm use default` 由 `.bashrc` 末尾静默执行,非交互 login shell 不加载 nvm,属预期。

## 禁止动作

- `kill -9` 服务主进程(绕过优雅关停,在途轮全部变残影)。
- 手改 `apps/server/data/open-go-work.db` 表结构(迁移走 alembic)。
- 把 `.env`、`creds.json`、OSS 配置的内容贴进任何外部输出。
