# Docker Rootless 运维手册

> 2026-10-20 首版(双 daemon 并存)· **2026-11-06 大修:收敛为单 rootless daemon**,
> rootful 已停用退役。迁移实录见 `apps/server/data/work/p1/deliver/docker-rootless-migration-report.html`。
> 适用对象:接手本机运维的人(包括未来的自己)。

## 一、架构总览:单 rootless daemon(2026-11-06 起)

| 项 | 值 |
|---|---|
| daemon | systemd **user** 单元(`docker.service` + `docker.socket`),linger 已开 |
| socket | `unix:///run/user/1000/docker.sock` |
| 存储 | `~/.local/share/docker`(容器内 root → 宿主 admin,userns 映射 100000+) |
| 端口特权 | 80/443 由两项双保险放行:①`/usr/bin/rootlesskit` 已 `setcap cap_net_bind_service` ②`/etc/sysctl.d/99-rootless-ports.conf`(`ip_unprivileged_port_start=80`) |
| **已退役** | rootful daemon(`systemctl disable --now`,2026-11-06);`/var/lib/docker` 505M 残壳保留至观察期结束(约 11-13)后清理 |

**在跑的业务(9 容器)**:

| 栈 | 容器 | compose 位置 |
|---|---|---|
| open-go-work 网关记账 PG | `open-go-work-gw-pg`(litellm 记账库,`restart: always`) | 平台模型页管理,无 compose |
| **codeyang-resume** 对外站 | nginx(80/443,真证书 `resume.nodetime.top`)/ server / web / chat / db(PG18)/ certbot(12h 自动续期) | `~/workspace/codeyang-resume-online/deploy/compose.yaml + compose.prod.yaml`(HTTPS 叠加层),项目名 `-p codeyang-resume` |
| **evacuation** 小栈 | mgmt(8080)+ quick-tunnel(cloudflare) | `~/workspace/go-test/docker-compose.yml` |

⚠️ quick tunnel 的公网 URL **每次重启会变**;生产化需换 cloudflare named tunnel。

**Langfuse 六容器:2026-10-23 起停用**(数据卷保留在 rootless,`~/services/langfuse` 随时 `docker compose up` 复活),运维章节见文末附录。

## 二、日常操作速查

```bash
# 脚本/定时任务里必须显式(当前 context 默认已是 rootless,显式写防漂移)
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock

# resume 站(生产)
cd ~/workspace/codeyang-resume-online
docker compose -p codeyang-resume --env-file .env \
  -f deploy/compose.yaml -f deploy/compose.prod.yaml ps     # 状态
docker compose -p codeyang-resume --env-file .env \
  -f deploy/compose.yaml -f deploy/compose.prod.yaml up -d  # 改 compose 后应用
docker logs --tail 50 codeyang-resume-nginx-1               # 单容器日志

# evacuation
cd ~/workspace/go-test && docker compose ps

# 全局水位
docker ps --format "{{.Names}}: {{.Status}}"
docker stats --no-stream
```

## 三、资源限额:已天然生效,改限额就改 compose

- 本机 systemd 255 对 user slice **默认委派 cpu/memory/pids**,rootless 下的 `--memory` /
  compose 限额直接生效,不需要额外配置
- 实测口径(换机/升级系统后重跑一次):

```bash
docker run --rm -m 64m python:3.12-alpine python -c "a='x'*10**9"
# 期望:exit=137(SIGKILL/OOM)。exit=0 = 委派失效,内存限额形同虚设,立刻排查
```

**血泪调参(勿动)**:Langfuse `langfuse-web` 限额曾调至 **1792M**(1536M 实测 OOM 循环)。
栈已停,复活时沿用此值,并保留 `NODE_OPTIONS=--max-old-space-size=1536`。

## 四、排障手册(按症状)

**症状:resume 站 502/容器 unhealthy**
```bash
docker ps --format "{{.Names}}: {{.Status}}"           # 全景,重点 nginx/server
docker logs --tail 30 codeyang-resume-nginx-1           # nginx emerg 多为 upstream DNS
docker compose -p codeyang-resume --env-file .env \
  -f deploy/compose.yaml -f deploy/compose.prod.yaml \
  up -d --force-recreate nginx                          # 网络状态陈旧时强制重建
```

**症状:nginx 报 `host not found in upstream "headlamp"`**
k3s 已卸载(2026-11-05),conf 中 headlamp 块已注释停用
(`runtime/default.conf`,原文件备份 `.bak-headlamp`)。k3s 回归时取消注释并恢复 headlamp 容器。

**症状:certbot 报 `Another instance of Certbot is already running`**
锁文件残留(迁移时从旧卷带入过):
```bash
docker exec codeyang-resume-certbot-1 sh -c \
  'rm -f /var/lib/letsencrypt/.certbot.lock /var/log/letsencrypt/.certbot.lock /etc/letsencrypt/.certbot.lock'
# 然后手动续期演练验证:
docker exec codeyang-resume-certbot-1 certbot renew --dry-run --webroot -w /var/www/certbot
```

**症状:容器起不来且报 blob not found**
镜像层丢失(2026-11-06 rootful 迁移时已见此形态:containerd 数据被清后元数据成孤儿)。
唯一解:源码重建(`docker compose build`)或重新 pull;**运行中的容器会靠挂载保持假活,
停止即真死**,不要指望它。

**症状:docker 命令报 Cannot connect**
```bash
systemctl --user status docker.service       # user 级服务
systemctl --user restart docker.service      # 起 daemon(容器自动跟随)
loginctl show-user admin -p Linger           # 应为 yes
```

**症状:特权端口绑不上(80/443 permission denied)**
双保险检查:①`getcap /usr/bin/rootlesskit` 应含 `cap_net_bind_service=ep`
(丢了重设:`sudo setcap cap_net_bind_service=+ep /usr/bin/rootlesskit` 并 `systemctl --user restart docker.service`)
②`sysctl net.ipv4.ip_unprivileged_port_start` 应为 80(配置在 `/etc/sysctl.d/99-rootless-ports.conf`)。
**注意 setcap 后必须重启 daemon 才生效**(已运行的 rootlesskit 不继承新 capability)。

**症状:怀疑打到了错误的 daemon**
2026-11-06 起 rootful 已退役,裸 `docker` 打不通就是异常;
`docker context ls` 看 `*` 在哪,`docker info | grep -i rootless` 应有输出。

## 五、镜像管理

单 daemon 后不再有跨 daemon 搬运场景。镜像来源两类:
- 官方镜像:`docker pull`(postgres:18-alpine / nginx:1.27-alpine / certbot / cloudflared …)
- 本地构建:resume 三件套 `docker compose -p codeyang-resume --env-file .env -f deploy/compose.yaml build`;
  evacuation `cd ~/workspace/go-test && docker build -t evacuation-mgmt:latest .`

**历史教训(2026-11-06)**:rootful daemon 的镜像 blob 与 /var/lib/containerd 同生共死,
k3s 卸载连带清空后,运行中容器靠「挂载保持」假活、停止即真死、save 全灭。
rootless 的 blob 在 `~/.local/share/docker/containerd/`,**任何涉及该目录的清理前必须 `docker ps` 确认**。

## 六、备份与恢复

**备份固化位置**:`/data/docker-migration-backup/`(2026-11-06 迁移时全量快照,含 PG18 数据/certbot 全套/evac db/ compose 归档)。

```bash
# 例行备份(resume db)
docker exec codeyang-resume-db-1 pg_dump -U resume resume \
  > /data/backups/resume-$(date +%F).sql
# certbot 证书目录(丢了要重签,邮件通知会断)
sudo tar czf /data/backups/certbot-conf-$(date +%F).tgz \
  -C /home/admin/.local/share/docker/volumes/codeyang-resume_certbot-conf/_data .
```

## 七、安全边界:rootless 给了什么、没给什么

**给了**:全机零 root Docker(daemon 不以 root 跑,rootful 已退役);容器内 root 映射为宿主
admin(userns 隔离);单容器逃逸后拿到的是普通用户权限,不是宿主 root。

**没给**:内核仍共享(容器逃逸 + 内核漏洞组合仍可打到宿主);`/home/admin` 下可见文件仍是
攻击面。**跑不可信代码(未来租户执行层)仍需 microVM/gVisor 级硬隔离**——参见
`deliver/container-tenant-isolation-2026-10-20.md` 第五节演进基调,届时以此手册为底座叠加强隔离层。

---

## 附录 · 历史章节(2026-10-20 双 daemon 时代存档)

以下内容已过时,保留供考古:双 daemon 形态(rootless 跑 Langfuse / rootful 跑 resume 系)、
跨 daemon 镜像搬运管道(save | load 双 --host)、Langfuse 升级与回滚(回 rootful 逃生路)、
Langfuse 备份(pg_dump + minio tar;CH trace 明细不备份)、CH 锁 24.1 血泪
(25.x 单机隐式 cluster 触发 v3 迁移崩,`CLICKHOUSE_CLUSTER_ENABLED=false` 必须显式)。
完整原文见 git 历史(本文件 2026-11-06 前版本)。

---
*实施记录:2026-10-20 rootless 化(20 分钟零事故);2026-11-06 单 daemon 收敛(约 1.5 小时,
三红灯全解,终态 9/9 容器在线、真证书 HTTPS 200、certbot 演练全过;详见
`apps/server/data/work/p1/deliver/docker-rootless-migration-report.html`)。*
