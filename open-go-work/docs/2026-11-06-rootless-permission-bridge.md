# Rootless Docker 权限桥接配方:宿主 ↔ 容器的文件操作

> 2026-11-06 实测验证(本机 rootless,九容器生产环境)· 姊妹篇:
> `2026-10-20-docker-rootless-ops.md`(单 daemon 运维手册)
>
> 场景背景:rootless docker 的 userns 映射让「宿主 root 拥有的目录挂给容器」写不进、
> 「容器产生的文件」宿主其他用户动不了——本篇给三个实测打通的配方。

## 〇、先记住映射公式(一切配方的地基)

`/etc/subuid:admin:100000:65536`——本机映射池:

| 容器内身份 | 宿主机真实身份 | 备注 |
|---|---|---|
| **uid 0(容器 root)** | **uid 1000(admin,普通用户)** | 核心映射:容器 root 落地是普通用户 |
| uid 1..65535 | uid 100001..165535(子UID池) | 宿主用户列表里不存在的「影子身份」 |
| 宿主 root(0) | 容器内 uid 65534(nobody) | 反向:宿主 root 的文件在容器视图里属「无主之物」只读 |

推导出的两条铁律:
1. **想让容器(root)可写宿主目录 → 宿主侧把目录 chown 给 uid 1000(admin)**
2. **容器 root 写的文件,宿主侧属主永远是 admin**——root 本人 `sudo` 直接操作(天然无视权限位),无需任何配置

## 一、配方一:root 拥有的目录挂给容器可写

**问题**:宿主目录 `root:root` 直接挂进 rootless 容器,容器内写报 `Permission denied`
(该目录在容器映射视图里属「uid 65534 陌生人」,且 others 无写权)。

**配方(一行)**:

```bash
sudo chown -R 1000:1000 /data/你的目录
# 然后正常挂载,容器内以 root 身份读写畅通
```

**实测记录**:chown 前容器写入 `Permission denied`;chown 后容器内 `uid=0` 写入成功。
副作用:宿主上 root 直接写该目录仍可(`sudo`/root 无视权限位),仅「root 手滑不带 sudo」的
场景会受阻——可接受。

## 二、配方二:宿主 root 操作容器产生的文件

**结论:零配置。** 容器里 apt 装的软件本体只存在于容器的 overlay 层(宿主文件系统无感知);
容器产生到挂载卷的数据,宿主侧属主是 admin/root——root 以 `sudo` 读写改删全通。

注意区分:能被宿主操作的是**挂载卷里的数据**;容器镜像层里的软件本体(host not found),
要动它请 `docker exec` 进容器,或重建镜像。

## 三、配方三:授权其他普通用户操作容器文件(组共享,实测双向全通)

**问题**:容器写入的文件宿主侧属主 uid 1000(admin),其他普通用户(如 testuser)
默认只读,写不了。

**配方(一次性配置)**:

```bash
sudo groupadd sharegrp                          # 建共享组
sudo usermod -aG sharegrp 目标用户               # 授权对象入组(admin 无需入组)
sudo chown -R 1000:sharegrp /data/你的目录        # 宿主1000(=容器root) + 共享组
sudo chmod -R 2775 /data/你的目录                 # setgid 是灵魂:容器新建文件自动继承共享组
```

**实测记录(双向)**:
- 容器(root)写 `container-new.txt` → testuser 读取 ✓
- testuser 写 `testuser-writes.txt` → 容器(root)读取 ✓
- `2775` 的 setgid 让容器 root 新建的每个文件宿主侧组自动落 sharegrp——**授权一次永久有效,新文件不再 chmod**

用户需重新登录(或 `newgrp sharegrp`)使组生效。

## 四、配方四(进阶):单用户细粒度授权(ACL)

不想建组、只给某一个用户授权时,ACL 更细(本机需先 `sudo apt install acl`):

```bash
sudo setfacl -R -m u:目标用户:rwx -m d:u:目标用户:rwx /data/你的目录
# -m 现有文件立即生效;d: default 让新建文件自动继承
```

## 五、⚠️ 反模式:不要用 docker 组解决目录问题

把用户加进 `docker` 组确实能操作容器,但 rootless 架构里 docker 组成员 = **完全控制
daemon** = 该用户所有容器/卷的生杀大权——权限比「读写一个目录」大几个数量级。
目录级诉求用目录级解法(chown / setgid / ACL),**权限最小化原则在 rootless 下依然适用**。

## 六、实测环境与方法(可复现)

- 本机 rootless(九容器生产环境),debian:bookworm-slim 作试验容器
- 场景一:`root:root` 目录挂载 → 容器写 Permission denied(复现)→ chown 1000:1000 → 容器内
  `uid=0` 写入成功
- 场景三:`useradd testuser` + `sharegrp` + `2775` → 容器写/testuser 读 ✓、testuser 写/容器读 ✓
- 验证后测试用户与目录已清理

---
*姊妹篇:`2026-10-20-docker-rootless-ops.md`(单 daemon 运维手册)、
`2026-11-06-rootless-migration-report.html`(收敛迁移实录)。*
