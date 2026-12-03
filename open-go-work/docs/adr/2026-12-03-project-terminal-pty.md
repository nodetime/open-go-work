# ADR-015 · 项目终端入口:进程内 PTY + WS 直连

日期:2026-12-03 · 状态:已接受(三决策点按调研推荐项拍板:纯 Python 内嵌 / 项目页全屏 / 懒起+闲置 10 分钟回收;2026-12-03 用户复盘改两处:回收 30→10 分钟、env 由剔除改为完整继承) · 前置:P2 WS 推送(`/ws/events` 首条消息鉴权模式,86a5366)

## 背景

1. **操作面缺一个口。** 控制台对项目的操作全是结构化 API(文件 CRUD / 上传 / git 面板 / 聊天),但「直接进去敲命令」没有入口——排障(看 deploy 日志、pip/npm 装依赖、git 复杂操作、跑脚本)要 SSH 上去 `cd data/work/pN`,手机上基本做不到。
2. **调研结论(2026-12-03,`deliver/2026-12-03-project-terminal-research.md`)。** Orca 同能力 = node-pty + `@xterm/headless` 状态机 + 20+ 文件做进程收尸——常驻多会话产品的规格;我们单机单用户,Python 标准库 `pty` 足够,MVP 三五百行。
3. **基础设施已备。** P2 的 `/ws/events` 建立了浏览器 WS 的鉴权模式(首条消息带 key,不进 URL);项目 API 家族(`/api/projects/{id}/...`)与前端 `pages/projects/` 双版现成。

## 决策

### D1:纯 Python 进程内 PTY(路线 1)

不引 node sidecar、不引 ttyd。PTY 宿主 = 服务进程内 asyncio,新文件
`infrastructure/pty_terminal.py`:

```python
master, slave = pty.openpty()
proc = subprocess.Popen(
    ["/bin/bash", "-l"],                     # login shell:读 profile,PATH 自带 nvm node
    cwd=project_dir,                          # = data/work/<pN>
    stdin=slave, stdout=slave, stderr=slave,  # 三流合一进 PTY
    start_new_session=True,                   # 自成进程组:Ctrl+C=killpg 该组,不溅服务
    env={**os.environ, "TERM": "xterm-256color"},
)
os.close(slave)                               # 父进程不留 slave 副本,否则收不到 EOF
os.set_blocking(master, False)                # 非阻塞,loop.add_reader 驱动读循环
```

尺寸:客户端 resize 时 `fcntl.ioctl(master, TIOCSWINSZ, pack("HHHH", rows, cols, 0, 0))`,
连接建立即先按当前视口设一次(vim/htop 依赖)。
高吞吐吞吐上限:master 读块 64KB、单次 WS 帧上限对齐服务现有配置;狂 cat 大文件掉帧可忍
(单用户),不忍的下一步是 D6 的宿主升级,协议不动。

### D2:WS 协议与鉴权(抄 P2 模式)

端点 `GET /ws/terminal/{project_id}`。**首条消息鉴权** `{"type":"auth","key":"..."}`
(浏览器 WS 带不了自定义 header,密钥不进 URL 不进日志),失败立即关;鉴权通过才
spawn/复用 PTY。之后双向 JSON 文本帧:

| 方向 | type | 载荷 | 说明 |
|---|---|---|---|
| C→S | `input` | `data: str` | 写 master(bash stdin) |
| C→S | `resize` | `rows, cols` | ioctl 设窗口 |
| C→S | `ping` | — | 保活,服务端回 `pong` |
| S→C | `output` | `data: str` | master 读到的输出,**40ms 合并节流**(终端手感比 P2 的 250ms tick 密) |
| S→C | `exit` | `code` | bash 退出,前端收尾回项目页 |
| S→C | `replay` | `data: str` | 重连时环形缓冲整段重放,之后接增量 |

字节流安全:PTY 是字节流,UTF-8 序列可能跨读块截断——服务端用增量 UTF-8 decoder
(`codecs.getincrementaldecoder`),不整段 decode。

### D3:生命周期(懒起 + 闲置回收)

- **懒起**:打开终端视图才 spawn;每 `project_id` 至多一个活跃 PTY(dict 管理),
  重复打开(手机+桌面接力)= 附加到同一 PTY,双连接各收 `output` 广播、均可写。
- **闲置回收**:10 分钟无 `input` **且** PTY 无前台进程在跑,才回收(用户复盘定:
  30 分钟太养)。前台进程判定用 `tcgetpgrp(master)` ≠ bash 自身进程组——比读
  `/proc/stat` 的 pgid 字段直接(那是 ADR 初稿的错案:bash 的 pgid 恒定,量它测不出
  前台;tcgetpgrp 才是内核视角的前台组,评审后回写)。dev server、vim 这类前台
  程序在跑的终端永不收,被收的只是干晾着的提示符,丢了也只损失一个 shell(replay
  兜底)。自然退出(exit/Ctrl-D)的死终端由同一清扫摘除,不占闲置判定。
- **回收 = 杀进程树**:`killpg(bash_pgid, SIGTERM)` → 1s 后仍活 `SIGKILL`(bash 自成
  进程组,组杀一次清;孙进程逃逸由 `start_new_session` + 组杀兜住)。杀后 `wait()`
  收尸,fd 关,dict 摘除。
- **服务重启 = 终端全丢**(不做 Orca 式热交接),重连 = 新 bash + `replay` 环形缓冲
  (2000 行 / 256KB 先到为准),手机切后台回来画面不白。

### D4:安全边界

- 鉴权并入 admin key 体系;终端 = 全权 shell,风险与现有「文件管理可删任意项目文件」
  **同级**,不新增暴露面。公网走现有 nginx 的 WS 段(P2 已配 upgrade),不另开端口。
- 红线:终端内 Ctrl+C 是 `0x03` 字节写进 PTY,由内核线路规程转发给**前台进程组**;
  服务进程不在该组(且是不同会话),与 `/api/abort` 杀自己那条红线完全无关。
- bash 环境:**完整继承服务 env(仅设 TERM),不剔除密钥键**(用户拍板)。理由:密钥
  本来就落在 `apps/server/.env` 文件里,有 shell 就能读文件,env 剔除是伪安全,只破坏
  「终端=完整环境」——终端里手动跑 `claude`(ADR-014 D6 保留的人工直连通道)、
  deploy 脚本、curl 本机 API 都是一等场景,env 缺了反而废。

### D5:前端形态(项目页全屏)

- 项目卡新增「终端」按钮 → 全屏终端视图(`pages/projects/` 下新组件,Desktop/Mobile
  共用)。xterm.js 用 `@xterm/xterm` **稳定版 + fit addon**(不上 beta、不上 webgl,
  DOM/canvas 渲染单用户够)。
- 移动端:底部常用键条(Esc / Tab / Ctrl / C / ↑ / ↓ / ^C 组合)可收起——手机无实体键,
  光靠软键盘点不动 vim。
- 断线重连:复用 chatSocket 的状态机思想(退避重连),重连成功先收 `replay`;
  bash `exit` 后自动返回项目页。
- 一期明确不做:分屏、多终端 tab、SSH 远端主机、主题定制、跨项目终端切换。

### D6:回滚与演进

纯增量:一个新 infrastructure 文件 + 一条 WS 路由 + 前端一个视图,不动任何现有路径,
无数据格式。下线 = 摘路由删组件。若将来要 SSH 远端 / 多 tab / 高吞吐,升级 node
sidecar 宿主(node-pty + `@xterm/headless`,Orca 同款)——D2 协议不变,只换宿主。

## 后果

**正**:零新依赖零新进程;排障 / 装依赖 / git 操作手机直达;与聊天共用同一套 WS 鉴权
心智;同项目双端接力(手机开的终端桌面接着用)。

**负**:Python 转发高吞吐略糙(cat 仓库级大文件时);服务重启丢会话(重开即新);
admin key 泄漏后果从「可删文件」扩到「可开 shell」(本就同级——.env 文件本就可读,
终端不改变可达性)。

## 验收清单(一期)

1. 打开项目 → 终端 → bash 提示符;`node -v` / `git status` / `python3` 可用(PATH 带 nvm)。
2. vim / htop 可用,手机横竖屏 resize 正确,窗口尺寸跟随。
3. Ctrl+C 只杀前台命令,服务与父会话无恙;`exit` 后视图回项目页,PTY 无残留(`ps` 验)。
4. 手机切后台 5 分钟回来,画面完整(replay 生效)。
5. dev server 跑着闲置 1 小时不被回收;纯闲置 10 分钟被回收、进程组无残留。
6. 无 key / 错 key 连 WS 立即断;不存在的 project_id 拒绝。
7. 终端里 `claude` 能唤醒并正常对话(人工直连通道,完整 env 不剔除)。
