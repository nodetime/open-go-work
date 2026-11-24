# ADR-013 · 项目级站点能力:临时站点发布与全局端口登记

- 日期:2026-11-21
- 状态:已批准,待实施
- 范围:apps/server(站点运行器/端口仲裁/探活/MCP)、apps/web(全局端口登记页 + 项目站点卡片)、项目工作区结构(sites/ 新流)、IM 指令(/站点)
- 关联:ADR-002(项目三流布局——sites/ 为第四条流)、ADR-004(systemd user 运维经验)、容器化路线(执行面二期归宿)
- 竞品参照:Codex/ChatGPT(托管与环境分离,推 Vercel/ChatGPT Sites)、Qoder(云环境 + IDE 预览)、Cloudflare Worker Previews(Agent 改动即预览)——共性:**Agent 写完 → 一键临时 URL → 人看 → 迭代**

## 1. 背景

平台的项目是「能产出东西的工作区」,但产出的动态服务(python/node/go
起的前后端程序)只能死在终端里:AI 程序把服务跑起来,进程随会话消亡,
人没有一个稳定 URL 可看,也没有任何登记与回收机制。

行业已经把「Agent 写完 → 一键临时 URL」做成闭环标配。本项目缺的是:

- 站点声明与运行状态的**存放**(项目级自治)
- 端口分配的**全局仲裁**(防冲突,平台本职)
- 进程的**托管与探活**(崩溃可感知)
- **发布/暂停/恢复/删除**的控制面(IM/Web/MCP 三层)

## 2. 决策

1. **双层元数据**:项目级 `<项目>/sites/site.db`(SQLite,站点自治真源,
   AI 程序可直接读写声明)+ 平台级 `port_registry` 全局端口登记表
   (中心仲裁真源)。发布时平台仲裁,通过后双写。
2. **运行时 = systemd user unit 模板实例化**(`open-go-work-site-p{pid}-{站点名}.service`,
   `Restart=on-failure`):复用平台现有 systemd user 运维经验,零新依赖。
   运行器抽象成接口,容器化路线落地后可换 compose 实现(DB 模型通用)。
3. **端口段 4700–4799** 全局登记仲裁:发布时先查登记、再实测 bind,
   双过才启动;冲突即失败并精确指明占用者。
4. **暴露方式 v1 = ip:port 直连**(默认 0.0.0.0,暴露面由部署机防火墙
   决定);域名/DNS/HTTPS/容器隔离为二期。
5. **配额:每项目 ≤3 站点**(硬限制);其余资源暂不设限。
6. **控制面三层同一语义**:平台级 MCP 工具(带 project_id)+ IM `/站点`
   指令族 + Web(项目站点卡片 + 全局端口登记页)。

### 2.1 备选方案的否决记录

- **中心库单真源**(平台 db 记一切,项目目录只留声明):被否——用户拍板
  项目级自治 sqlite,CC/AI 程序不依赖平台 API 即可声明站点。
- **容器版**:隔离强但工程量大,且依赖容器化路线落地;列为运行器二期
  实现,不做一期。
- **外部托管编排**(Vercel/Cloudflare):不可控、国内访问与密钥管理复杂,
  否。

## 3. 细节设计

### 3.1 数据模型

项目级 `sites/site.db`:

```sql
CREATE TABLE sites (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,          -- 站点名(英文/数字)
  dir TEXT NOT NULL,                  -- 相对项目根的服务目录
  cmd TEXT NOT NULL,                  -- 启动命令原文(node index.js / python -m http.server 8080 / ./main)
  port INTEGER,                       -- 期望端口;NULL = 平台分配
  status TEXT NOT NULL DEFAULT 'registered',
              -- registered → running ⇄ paused;failed/dead 终态可恢复重入
  created_at TEXT, updated_at TEXT,
  last_probe_at TEXT, probe_ok INTEGER DEFAULT NULL
);
```

平台级(平台 db 新表,全局唯一真源):

```sql
CREATE TABLE port_registry (
  port INTEGER PRIMARY KEY,           -- 全局唯一 = 仲裁依据
  project_id INTEGER NOT NULL,
  site_name TEXT NOT NULL,
  bind_ip TEXT NOT NULL DEFAULT '0.0.0.0',
  status TEXT NOT NULL,               -- running/paused/dead/released
  registered_at TEXT, last_probe_at TEXT, probe_ok INTEGER
);
```

### 3.2 生命周期(状态机)

```
registered --发布--> running ⇄ paused
     |                  |
     |                  |--探活3连败--> dead --恢复--> running
     |--发布失败--> failed(端口回收,声明保留)
删除:杀进程 + 回收登记 + 删声明(全链清)
```

- **发布**:配额检查(≤3)→ 端口仲裁(登记查重 + 系统 bind 实测)→
  systemd 实例化启动 → 探活 ok → running,双写登记
- **暂停**:停 unit 保声明,**端口保留登记**(防抢占),状态 paused
- **恢复**:同端口重新启动 → 探活 ok → running
- **崩溃**:探活连续 3 次失败 → dead + IM 告警「站点X 挂了(项目Y)」

### 3.3 端口仲裁与探活

- 端口段 **4700–4799**(避开 8300 平台 / 4600 网关 / 6768 orca / 3000 系)
- 仲裁两查:①平台 port_registry 查重(精确到占用者)→ ②系统实际 bind
  探测(防段外程序占港)——任一失败即发布失败,回执指明原因
- 探活:平台定时器 60s 全量,TCP 连通 + HTTP GET /;结果双写两级表
- 日志:站点 stdout/stderr → `sites/logs/<name>.log`(滚动截断)

### 3.4 控制面(三层同语义)

| 层 | 形态 |
|---|---|
| MCP(平台级) | 新增平台 MCP server,工具 `site_publish / site_pause / site_resume / site_delete / site_list / site_probe`,一律带 `project_id` |
| IM 指令 | `/站点 发布 名字 目录 命令 [端口]`、`/站点` 列表、`/站点 暂停\|恢复\|删除 名字`;发布回执带完整 URL |
| Web | 项目视图「站点」卡片(列表/状态灯/操作钮)+ 平台级**全局端口登记页**(项目/ip/端口/站点/时间/状态/探活,支持手动释放) |

CC 自治路径:AI 程序直接写项目 `sites/site.db` 声明 + 经 MCP 发布——
**声明自治,执行经平台仲裁**。

### 3.5 安全与约束

- 每项目 ≤3 站点(硬限制,发布时配额检查)
- 端口只允许 4700–4799 段(声明段外端口一律 422)
- 站点 = 对外暴露任意代码:v1 暴露面由部署机防火墙决定,文档明示风险;
  容器隔离二期
- 发布 v1 不强制 plan 审批(发布回执可感知),审批开关列入二期

## 4. 验收场景

1. node 起服务 → `/站点 发布 web . "node index.js"` → 微信收到
   `http://<ip>:4701` → 浏览器通 → 探活绿
2. `/站点 暂停 web` → 访问失败、状态 paused、端口保留 → 恢复 → 同端口复活
3. 端口冲突:另一项目发布同端口 → 失败回执精确指明占用者
4. 杀站点进程 → 探活 3 连败 → dead + 微信告警 → `/站点 恢复` 复活
5. 全局端口登记页可见全部项目的站点与探活状态,可手动释放

## 5. 后果

- **+**:Agent 开发闭环补上「发布即得 URL」一环;端口全局可审计;
  崩溃可感知可自愈;项目级自治与平台级仲裁分层,天然向多租户容器版演进
- **−**:新增一类长驻进程(站点),与 CC 池共享机器资源,需观察内存;
  站点进程同机同权限(容器前),依赖防火墙兜底暴露面
- **二期路线**:域名/DNS/HTTPS 反代 → 容器隔离(运行器换 compose 实现)→
  TTL 自动回收 → 发布审批开关 → Secrets 对接(站点环境变量经凭证中心)
