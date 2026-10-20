# Docker Rootless 运维手册

> 2026-10-20 实施并验证 · 本机(wxrot 生产机)双 daemon 形态的日常操作、排障与备份恢复。
> 适用对象:接手本机运维的人(包括未来的自己)。

## 一、架构总览:双 daemon 并存

| | rootless daemon | rootful daemon |
|---|---|---|
| socket | `unix:///run/user/1000/docker.sock` | `unix:///var/run/docker.sock` |
| 跑什么 | **Langfuse 六容器**(观测栈) | **codeyang-resume 一家人**(chat/web/nginx/db/certbot)+ headlamp + cloudflared |
| 存储位置 | `~/.local/share/docker` | `/var/lib/docker` |
| 进程形态 | systemd **user** 单元(`docker.service` + `docker.socket`) | 系统 `docker.service` |
| 以谁的身份 | `admin`(userns:容器内 root → 宿主 admin,uid 映射 100000+) | root |

**CLI 默认走向**:当前 context 是 `rootless`,**裸 `docker` / `docker compose` 命令默认打 rootless**。
要操作 rootful(resume 系),必须显式:

```bash
docker --host unix:///var/run/docker.sock ps          # 一次性
DOCKER_HOST=unix:///var/run/docker.sock docker ps     # 整 shell 会话
```

千万别在 rootful 里跑 Langfuse 的 compose(会在错误的 daemon 里建栈)。反之亦然。

## 二、日常操作速查

```bash
# 一律先带 rootless 环境(脚本/定时任务里必须显式)
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock

cd ~/services/langfuse
docker compose ps                    # 状态
docker compose logs -f langfuse-web --since 5m
docker compose restart langfuse-web  # 单容器
docker compose up -d                 # 改 compose 后应用
docker stats --no-stream             # 内存水位(重点盯 web ≤ 1.7G)
```

开机自启已就绪,无需人工干预:linger 已开(`loginctl show-user admin -p Linger` = yes),user 级
docker.service 随用户 slice 起,容器 `restart: always` 跟随。

## 三、资源限额:已天然生效,改限额就改 compose

- 本机 systemd 255 对 user slice **默认委派 cpu/memory/pids**,rootless 下的 `--memory` /
  compose `deploy.resources.limits.memory` 直接生效,不需要额外配置
- 实测口径(换机/升级系统后重跑一次):

```bash
docker run --rm -m 64m python:3.12-alpine python -c "a='x'*10**9"
# 期望:exit=137(SIGKILL/OOM)。exit=0 = 委派失效,内存限额形同虚设,立刻排查
```

**血泪调参(勿动)**:`langfuse-web` 限额 **1792M**——启动峰值 V8 堆 ~759M+,1536M 实测 OOM
循环重启(RestartCount 飙);compose 里同时设了 `NODE_OPTIONS=--max-old-space-size=1536`。
降它之前先想想当初为什么调上去。

## 四、排障手册(按症状)

**症状:web 反复重启 / 页面时好时坏**
```bash
docker inspect langfuse-langfuse-web-1 --format 'RestartCount={{.RestartCount}}'
docker logs langfuse-langfuse-web-1 2>&1 | grep -E "FATAL|heap" | tail
# heap out of memory → 内存不足:确认限额未被改小;机器水位 free -m
```

**症状:Langfuse 收到 trace 但 UI 全空**
ingestion 验证的**唯一标准是 CH 计数**,不是 HTTP 200/201(端点收单≠落库,body 缺 id 会被
静默丢——实测教训):
```bash
docker exec langfuse-clickhouse-1 clickhouse-client --user clickhouse \
  --password "$(grep CLICKHOUSE_PASSWORD ~/services/langfuse/.env | cut -d= -f2)" \
  -q "SELECT count() FROM default.traces"
```
注意:v3 数据只在 ClickHouse,PG 的 traces 表恒 0,别被它误导。

**症状:起栈时 ClickHouse 报 "no Zookeeper configuration"**
CH 镜像必须锁 **24.1**(compose 已锁)。25.x 单机隐式 cluster 会触发 v3 迁移的
ReplicatedMergeTree 无 keeper 崩。另外 `CLICKHOUSE_CLUSTER_ENABLED=false` 必须在
web/worker env 里显式存在。

**症状:docker 命令报 Cannot connect**
```bash
systemctl --user status docker.service       # user 级服务
systemctl --user restart docker.service      # 起 daemon(容器自动跟随)
loginctl show-user admin -p Linger           # 应为 yes
```

**症状:怀疑打到了错误的 daemon**
`docker context ls` 看 `*` 在哪;`docker info | grep -i rootless`(有 = rootless)。

## 五、镜像搬运(rootful ↔ rootless)

没有共享存储,跨 daemon 传镜像走管道(**注意环境变量会盖过 --context,双侧都显式 --host**):

```bash
docker --host unix:///var/run/docker.sock save 镜像:tag \
  | docker --host unix:///run/user/$(id -u)/docker.sock load
```

Langfuse 常用六镜像:`langfuse/langfuse:3 langfuse/langfuse-worker:3
clickhouse/clickhouse-server:24.1 redis:7 postgres:17 cgr.dev/chainguard/minio:latest`

## 六、升级与回滚

**Langfuse 小版本升级**(同 v3 线):
```bash
cd ~/services/langfuse
# 改 compose 里镜像 tag(如 3.225.11 → 3.226.x),然后:
docker compose pull && docker compose up -d
curl -s http://127.0.0.1:3000/api/public/health   # 验版本号
```
升级前先备份(见下节)。CH 大版本**不要动**,锁 24.1。

**回 rootful(灾难逃生路)**:rootful daemon 一直活着,compose 文件通用:
```bash
docker --host unix:///var/run/docker.sock compose -f ~/services/langfuse/docker-compose.yml up -d
systemctl --user stop docker.service docker.socket   # 停 rootless 侧防端口抢占
```
数据不跟随(卷分家),但服务 2 分钟内恢复。

## 七、备份与恢复

观测数据当前价值密度低(可重建),但升级前花两分钟保个底:

```bash
mkdir -p ~/backups/langfuse-$(date +%F)
# PG(项目/密钥/用户)
docker exec langfuse-postgres-1 pg_dump -U postgres postgres \
  > ~/backups/langfuse-$(date +%F)/pg.sql
# minio(事件对象)
docker exec langfuse-minio-1 sh -c \
  'cd /data && tar cf - langfuse' > ~/backups/langfuse-$(date +%F)/minio.tar
```
恢复 = 起空栈后导入 PG + 解包 minio;CH 的 trace 明细默认不备份(丢了=观测历史清零,
INIT 与平台开关可重建项目骨架)。

## 八、安全边界:rootless 给了什么、没给什么

**给了**:daemon 不以 root 跑;容器内 root 映射为宿主 admin(userns 隔离);单容器逃逸后
拿到的是普通用户权限,不是宿主 root。

**没给**:内核仍共享(容器逃逸 + 内核漏洞组合仍可打到宿主);`/home/admin` 下可见文件仍是
攻击面。**跑不可信代码(未来租户执行层)仍需 microVM/gVisor 级硬隔离**——参见
`deliver/container-tenant-isolation-2026-10-20.md` 第五节演进基调,届时以此手册为底座叠加强隔离层。

---
*实施记录:2026-10-20 晚,迁移窗口约 20 分钟,零事故;实测内存限额 exit=137 验证通过。*
