# 故障排查手册(runbook)

按症状找条目;先跑 `python3 deploy/doctor.py` 拿客观数据再对照。

## 服务起不来 / 起了就挂

```bash
journalctl --user -u wx-rot-cc -n 50 --no-pager -o cat
```
- **`claude: command not found`** → unit 的 PATH 丢了 nvm bin:重跑
  bootstrap 的 systemd 段(幂等重写 unit)
- **端口占用** → `ss -ltnp | grep 8300`;旧进程未退等 graceful 120s 走完
- **`uv: command not found`** → unit 的 UV_BIN 绝对路径失效(uv 升级挪位):
  `which uv` 后重装 unit

## restart 后「界面装死」但服务 active

铁律:is-active 不算数。验证 `/api/build` 的 commit 是否等于目标——
不等于 = 起的还是旧进程(unit ExecStart 指错目录 / 没 daemon-reload)。

## 微信收不到回复

1. doctor 第 12 项(iLink 凭据)在不在;creds.json 丢失 = 掉线,管理台重新扫码
2. `journalctl` 里 grep `ilink`——网关 5xx/掉线有审计行
3. 消息进了但没回:看 `/api/messages` 流水,入站 pending 没出站 =
   Lanes 卡死(某轮 4h 超时)或 CC 池满,`/api/abort` 清场

## CC 任务全部失败

- `claude --version` 能否执行(unit PATH 同款环境)
- 订阅/凭证问题:CC 自身报错看 turn_event 的 error 事件
- 模型目录配了不通的网关条目:管理台「模型」页逐条 probe

## 数据要迁走 / 备份

三件套 = `apps/server/data/`(整目录)+ `~/.config/wxrot/`(技能包等)
+ unit 文件。详见 checklist.md 迁移段。

## 禁止动作

- ❌ `kill -9` uvicorn 主进程绕过 graceful(在途轮全部变残影)
- ❌ 手改 data/wxrot.db 结构(migrations 走 alembic)
- ❌ 把 .env / creds.json 内容贴进任何外部输出
