# 完整方案 · 执行面容器化:模板基座 × 技能分发 × CC 同源升级

日期:2026-10-23 · 状态:提案(完整版,合并前两篇并新增分发与升级体系)
前序:`container-executor-plan.md`(双轨执行锚点)· `container-executor-template-plan.md`(compose 模板基座)

---

## 第 1 页 · 总览:三支柱与一条主线

### 1.1 主线一句话

**平台是唯一的"内容权威源"(CC 本体、技能、模板都在宿主持有并版本化),容器只是"只读消费视图 + 项目私有状态"——升级与分发因此变成同一个动作:改宿主,容器跟随。**

### 1.2 三支柱

| 支柱 | 解决什么 | 机制核心 |
|---|---|---|
| ① 模板基座 | 执行环境可工厂化生产 | compose 模板 + env 实例化 + override 校验 |
| ② 技能分发 | 平台产出的技能传进容器项目 | 技能仓库 + **目录即分级** + 只读挂载 + symlink |
| ③ CC 同源升级 | 平台升级 CC,容器跟着升 | 单一安装源 `var/cc-dist` + `current` 原子切换 |

### 1.3 全景架构

```
宿主机(权威源与控制面)
├── var/cc-dist/v0.2.xx/          ③ CC 本体唯一安装(版本目录)
│   └── current → v0.2.xx         原子指针
├── var/skill-registry/           ② 技能仓库(git 版本化)
│   ├── shared/                   挂给容器的一切技能(放进来=分发)
│   └── internal/                 仅宿主默认会话(部署运维类,永不挂载)
├── deploy/executor/              ① compose 模板 + Dockerfile + 校验器
├── data/work/pN/                 锚点:工作区
├── var/cc-home/pN/               锚点:容器 CC 用户态
└── 平台服务(消息管线/审批/观测/credential)

容器 open-go-work-pN(消费视图)
├── /opt/cc        ← var/cc-dist/current      只读挂载(③ 全容器同源)
├── /opt/skills    ← var/skill-registry/shared  只读挂载(②)
├── /home/dev/.claude ← var/cc-home/pN        读写(项目私有)
├── /workspace     ← data/work/pN             读写(workspace 即项目本身,整体 rw)
└── PATH 前置 /opt/cc/bin;entrypoint 把 /opt/skills/* 链入 .claude/skills/
```

### 1.4 两条不变的体验承诺

1. **消息流入/流出零变化**:微信/Web 会话照旧,变的只是最后一跳 `spawn → docker exec`
2. **默认会话(宿主 CC)与容器 CC 永远同版本**:因为读的是同一个 `current` 指针——不存在"两边版本不一致"这个状态

---

## 第 2 页 · 技能仓库与分发体系

### 2.1 权威源:技能仓库(Skill Registry)

**位置**:`var/skill-registry/`,git 版本化(平台 UI 可编辑,每次改动自动 commit)。

```
var/skill-registry/
├── shared/                # 放进来 = 分发给所有容器(唯一开关)
│   ├── morning-brief/
│   ├── oss-share/
│   └── …
└── internal/              # 仅宿主默认会话可用,永不进任何挂载
    ├── open-go-work-deploy/
    └── …
```

**目录即元数据,零配置文件**:不放 registry.yaml、不放版本声明——`shared/` 与 `internal/` 两个文件夹定生死。要不要给容器,挪目录就完事;版本历史 git 全包了。

### 2.2 分发模型:全量挂载(shared 即视图)

- `shared/` 整目录**只读挂载**到每个容器 `/opt/skills`——不做逐项目订阅,不加管理面
- 容器 CC 看到的平台技能 = shared 目录的实时快照,平台新增技能全体受益,零配置
- `internal/`(部署/发版/运维类)不在任何挂载源里,容器 CC **不知道它的存在**——隔离靠目录物理位置,不靠过滤逻辑

### 2.3 容器内接入:symlink 合流

容器内 CC 的技能发现路径是 `~/.claude/skills/`。项目 packs(`--plugin-dir` 体系:zhipu-mcp/web-search/genui 等)按现状经 argv 传参挂载(`/opt/packs/<name>`,见第 5 页总表),与技能来源**合流不覆盖**:

```
/home/dev/.claude/skills/          # cc-home 卷(项目私有技能,容器 CC 自建)
├── my-local-skill/                # 项目自己产的,读写
├── morning-brief -> /opt/skills/morning-brief    # 平台技能(只读)
└── oss-share -> /opt/skills/oss-share
```

- 由容器 **entrypoint 脚本**在启动时为 `/opt/skills/*` 逐个建 symlink;**新增技能**时平台对受影响容器跑一次 `docker exec` 刷链接(秒级,不重启容器)
- 只读挂载保证容器内改不动平台技能(想改 → 走平台侧编辑,全项目受益)
- 平台技能与本地产能**同一目录同一语义**:容器 CC 视角里"我的技能"不分你我,触发机制(描述匹配)无差别

### 2.4 二进制依赖:直接复用宿主机

技能依赖的命令行工具(oss-share 脚本、ffmpeg 之类)**不搞声明式依赖清单**——这本就是容器模板的职责:

- 模板统一挂载宿主二进制区(如 `~/.local/bin` 选定清单)到 `/opt/hostbin:ro`,镜像 ENV 注入 PATH
- 要给容器加什么工具,改模板/override 挂载就完事(校验器白名单把关),与"任意给容器里加东西"同一条通道
- 想给全项目补齐 → 改模板;想给单项目 → 项目 override;**没有一个工具需要自己的元数据**

### 2.5 热更新语义

bind mount 直读宿主文件:平台侧改技能 → **容器内即时可见**(无需重建/重启)。

- 技能触发靠 SKILL.md 的 description 匹配,每轮重新读:下一条消息就用新版
- 会话上下文里已注入的旧版技能说明,靠会话自然演化消化(与宿主行为一致,不特殊处理)
- 版本回滚 = registry git revert,同样即时生效

---

## 第 3 页 · CC 本体:同源升级体系

### 3.1 为什么是"单源卷分发"而不是"镜像内置"

| 方案 | 升级动作 | 一致性 | 结论 |
|---|---|---|---|
| 镜像内置 CC | build 新镜像 → 推 tag → 逐项目 recreate | 好,但慢(全链 rebuild) | 留给 P3 多机/K8s |
| 容器内各自 npm 升 | 每容器执行升级命令 | **会漂移**,违背"平台升容器跟" | 弃 |
| **单源卷分发** | 宿主升一次,切 `current` 指针 | **天然同源**(同一份文件) | ✅ 采用 |

CC 本体与技能同构:都是"宿主权威 + 只读挂载"。**镜像管运行时(node 基座+bridge),卷管内容(CC 本体+技能)**——镜像因此极薄且极少变。

### 3.2 安装与版本布局

```
var/cc-dist/
├── v0.2.61/              # 完整安装(npm install --prefix 到此)
│   └── bin/claude
├── v0.2.64/
└── current -> v0.2.64    # 原子指针(ln -sfn 切换,毫秒级)
```

- 平台宿主升级脚本(`deploy/executor/cc-upgrade.sh`):装新版 → 冒烟验证 → 切指针
- **冒烟验证三关**:`claude --version` 正常 → `-p "回复 ok"` 走真实链路(经网关) → 抽一个容器项目 exec 同款冒烟
- 任何一关失败:指针不动,升级中止,宿主容器双双维持旧版——**不存在半升级状态**
- 回滚:`current` 指回旧版目录,同样毫秒级;保留最近 3 个版本目录,更旧的清盘

### 3.3 容器侧跟随机制

- 挂载:`var/cc-dist/current:/opt/cc:ro` —— **挂的是指针目录,不是具体版本目录**(容器内 `/opt/cc/bin/claude` 永远指向 current)
- `PATH` 前置 `/opt/cc/bin`(镜像内 ENV 固化)
- 默认会话(宿主)同样把 PATH 指向 `var/cc-dist/current/bin`——**两边读同一个文件,同版本是物理事实而非管理约定**

### 3.4 常驻池进程的滚动升级

挂载即时,但**已运行的 CC 池进程还是旧版**(进程加载在内存)。滚动策略:

1. 切指针后,平台标记「待升级」状态(项目列表打点)
2. **惰性滚动**:每个池进程在当前轮结束后、下一轮开始前,由平台择机优雅重起(`--resume` 接续会话,用户无感)——空闲项目立即滚,忙碌项目等它忙完
3. 紧急版(安全修复)可强制 drain-and-restart
4. 全部滚完,「待升级」标记清空

与现有 `_PooledSession` 生命周期管理(TTL/指纹切换回收)同构,复用回收钩子,不新造机制。

### 3.5 版本观测

`GET /api/executor` 返回:current 版本、各项目池进程运行版本、待升级清单——dashboard 一屏看清"谁还没跟上"。

---

## 第 4 页 · 全流程时序演练

### 4.1 场景 A:平台新增技能 → 容器项目用上

```
1. 平台 UI/git 把 cool-skill/ 放进 var/skill-registry/shared/
2. 平台:docker exec 逐容器刷 symlink(秒级,不重启)
3. 完。所有容器 CC 下一轮即见新技能
涉及状态:零丢失(锚点未动,容器未重建)
```

### 4.2 场景 B:技能内容修改 → 全容器热更

```
1. 平台编辑 SKILL.md 保存(registry 自动 commit)
2. 完。bind mount 直读,所有容器下轮生效
(挂载没变 → 不刷链接不重启,纯内容热更)
```

### 4.3 场景 C:平台升级 CC → 全容器跟随

```
1. cc-upgrade.sh:装 v0.2.65 → 三关冒烟 → current 切换
2. 宿主默认会话:下轮起进程即新版(池进程按惰性滚动)
3. 各容器项目:标记待升级 → 池进程逐个优雅重起(resume 接续)
4. dashboard:current=v0.2.65;运行中 5/6 已滚,1 忙碌等待
失败分支:冒烟不过 → 指针不动 → 平台与容器全部维持 v0.2.64,告警人工介入
```

### 4.4 场景 D:容器 CC 自产技能 → 反哺平台

容器 CC 在 `/workspace` 干活时产出了好技能(写在自己 cc-home 的 skills/):
- 平台 UI「技能仓库」页提供**收纳**动作:从项目 cc-home 拷入 registry(git 记录来源项目)→ 人工定目录(shared=分发 / internal=仅宿主)→ 可再分发给其他项目
- 技能生态形成闭环:**平台产出 → 分发容器 → 容器反哺 → 再分发**

---

## 第 5 页 · 目录与挂载总表(权威锚点地图)

### 5.1 宿主权威源区

| 路径 | 内容 | 变更者 | 版本化 |
|---|---|---|---|
| `var/cc-dist/` | CC 本体安装 + current 指针 | cc-upgrade.sh | 版本目录保留 3 代 |
| `var/skill-registry/` | 技能仓库(shared/ + internal/) | 平台 UI / 收纳动作 | git |
| `~/.local/bin`(选定清单) | 宿主二进制复用区 | 平台运维 | 模板/override 挂载声明 |
| `deploy/executor/` | compose 模板/Dockerfile/校验器 | 人工(git) | git + TEMPLATE_VERSION |

### 5.2 项目实例区与锚点

| 宿主路径 | 容器内 | 模式 | 语义 |
|---|---|---|---|
| `var/executor/pN/` | — | 平台生成 | 实例(env/渲染物/render.json/override) |
| `data/work/pN/` | `/workspace` | rw | 项目工作区**整体**(uploads/deliver/tmp/repos 约定结构自然在内,不做细分权限) |
| `var/cc-home/pN/` | `/home/dev/.claude` | rw | 容器 CC 用户态(会话/私有技能/settings) |
| `var/cc-dist/current` | `/opt/cc` | **ro** | CC 本体(全容器同源) |
| `var/skill-registry/shared` | `/opt/skills` | **ro** | 平台技能全量视图 |
| `apps/server/packs/` | `/opt/packs` | **ro** | 项目 packs(--plugin-dir 传参挂载,现状机制平移) |
| 宿主 bin 选定清单 | `/opt/hostbin` | **ro** | 二进制复用(模板职责) |
| — | `/tmp` 及其余 | 容器内自生自灭 | 不设计、不挂载,容器自己的事 |

**校验器新增铁律**:override 永远不得触碰上表 ro 项与锚点行;新增挂载仅限锚点子路径(白名单同前案)。

---

## 第 6 页 · 安全边界与校验体系(合并更新)

### 6.1 三层边界回顾 + 新增项

| 层 | 边界 | 本篇新增 |
|---|---|---|
| 网络隔离 | 仅回环映射平台端口;禁 host 网络 | — |
| 文件隔离 | 容器只见图表现 | ro 挂载保证平台内容不可被容器篡改 |
| 能力隔离 | cap_drop ALL / 只读 rootfs | **internal 技能对容器不可见**(目录物理隔离,不在挂载源) |
| 防自篡改 | — | **cc-home 内敏感子路径叠挂 ro**(抄 anthropic/sandbox-runtime 的 mandatory deny):`.claude/commands/`、`.claude/settings.json` 等用 ro 挂载盖在 rw 卷之上,容器 CC 无法给自己写"后门" |

### 6.2 校验器规则合并(v2)

在模板基座案白名单(挂载/网络/特权/危险物/资源)之上新增:

- override 新增 volume:源路径必须命中 `{workspace,cc-home}` 子路径或 `/opt/*` 下已有挂载点(不得覆盖 ro 项)
- override 不得修改 `image`/`build`(L0 归平台)
- override 新增 env:与平台注入的 credential/观测键冲突即拒(平台权威)

### 6.3 审计

- registry git log = 技能全历史;render.json = 每项目模板指纹;cc-dist 指针切换记录 journal
- 「谁在何时给哪个项目分发了什么」可完整回答

---

## 第 7 页 · 实施计划、决策点与风险

### 7.1 实施计划(修订)

| 阶段 | 内容 | 验收 |
|---|---|---|
| P0 | ExecutorBackend 抽缝(前案不变) | 零行为变化 |
| P1 | 模板基座落地(demo-app 试点)+ **cc-dist 单源化(宿主先切)** | 宿主默认会话从 var/cc-dist 跑;容器试点全链路等体验 |
| P2 | 技能仓库 + 目录分级分发 + 热更;CC 升级联动(惰性滚动);override 通道 | 场景 A-D 四演练全通过 |
| P3 | 全量切换;多机/K8s 时 CC 转镜像内置(同源卷是单机最优解) | 容器化路线 10-20 定案对齐 |

### 7.2 决策点(3 个)

1. **宿主二进制挂载范围**:全量 `~/.local/bin` vs 选定白名单清单?(建议:选定清单——oss-share 等无害工具进,部署脚本类不进;清单就是模板里几行)
2. **容器反哺技能的审核流**:自动收纳 vs 人工过目?(建议:人工——放进 shared/ 就是全量分发,值得一次过目)
3. **CC 冒烟验证强度**:三关(版本/宿主链路/容器抽样)够吗?(建议:够,再加第四关"观测打点到达"等 P2 观测恢复后补)

### 7.3 风险表

| 风险 | 缓解 |
|---|---|
| CC 新版不兼容会话格式 | 冒烟三关 + current 毫秒回滚 + 版本目录保 3 代 |
| 技能热更与进行中会话语义漂移 | 与宿主现状一致,接受;重大改版配合项目池重启 |
| 单源卷成单点(IO/损坏) | npm 安装可重建;ro 挂载多容器并发读安全;备份策略并入平台例行备份 |
| shared 技能与项目私有技能同名冲突 | registry 全局命名唯一 + entrypoint symlink 冲突检测(平台技能优先,告警) |
| 容器 CC 滥用出网能力 | 出网仅经平台代理(回环),可审计可切断 |

---

## 结语

三支柱合一后的平台形态:**宿主是大脑与仓库,容器是标准化的手脚**。技能从平台流向容器,价值从容器反哺平台,CC 本体一处升级处处生效——单机阶段的完整闭环,且每一步都不锁死 P3 的多机演进路。
