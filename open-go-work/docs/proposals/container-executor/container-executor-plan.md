# 架构方案 · 执行面容器化:双轨执行锚点

日期:2026-10-23 · 状态:提案(决策点 3 个) · 前序:容器化路线 2026-10-20 定案、docker rootless 运维手册(94e579d)

## 0. 一句话

**默认会话的 CC 留宿主机(管理员通道),其余 CC 全部进项目容器;消息流入/流出协议零变化,变的只是最后一跳从 `spawn` 变成 `docker exec`。**

## 1. 现状与问题

现状:所有 CC 都是 uvicorn 服务子进程,`claude -p` 直接 spawn 在宿主,cwd=项目工作区,共享宿主 `~/.claude`。

| 问题 | 说明 |
|---|---|
| 无边界 | CC 可触宿主全貌:HOME、全部项目、部署脚本、密钥文件 |
| 无隔离 | 项目间共享同一文件系统视角;CC 误操作跨项目可见 |
| 无配额 | 单个 CC 可吃满内存(7.1G 小机器,一次失控全平台抖) |
| 租户化无从谈起 | 多租户的前提是执行面可装箱、可计量、可驱逐 |

## 2. 目标架构

### 2.1 双轨执行面

```
                     ┌─────────────────────────────────┐
   微信 / Web ──────▶│  平台层(控制面,不变)              │
   (消息流入/流出)    │  消息管线 · turn_event · 审批 · 观测 │
                     └───────────┬─────────────────────┘
                                 │ ExecutorBackend(新抽象,统一接口)
              ┌──────────────────┴───────────────────┐
              ▼                                      ▼
   ┌─────────────────────┐              ┌─────────────────────────┐
   │ HostBackend(默认会话) │              │ DockerBackend(其余全部)   │
   │ 宿主直跑,特权通道      │              │ docker exec 进项目容器     │
   │ = 现状的 claude spawn │              │ 每项目一个 compose project │
   └─────────────────────┘              └─────────────────────────┘
```

**默认会话(这条对话)为什么留宿主**:容器编排者本身不能进容器——部署、发版、docker 运维、平台自身开发,这条通道必须能摸到宿主全貌。它是明面上的特权通道,文档写死、白名单唯一。

### 2.2 ExecutorBackend:那个「缝」

现在 `ClaudeCliRunner` 把「怎么起 CC」和「怎么喂消息」焊死在一起。抽出一个纯接口:

```python
class ExecutorBackend(Protocol):
    async def spawn(self, args, env, cwd) -> Process:   # 起 CC 进程(返回的 Process 统一 stdin/stdout/stderr 管道)
    async def probe(self) -> bool                        # 探针:后端活着吗(容器在跑吗)
    def describe_problem(self) -> str                    # 探针不 OK 的人话提示
```

- `HostBackend.spawn` = 现状的 `asyncio.create_subprocess_exec`,原样搬
- `DockerBackend.spawn` = `docker exec -i <project> claude <args...>`,env 经 `docker exec -e` 透传
- `_PooledSession`/stream-json 喂食/事件流解析**一行不改**——`docker exec -i` 保持 stdin 管道,与子进程管道在 asyncio 眼里是同一个东西。**这就是「消息体验不变」的技术锚点。**

### 2.3 容器与挂载设计(核心)

每个项目一个 compose project(rootless,复用既有运维手册),容器内 CC 的世界观 = 「项目即全世界」:

| 容器内路径 | 宿主锚点 | 语义 |
|---|---|---|
| `/workspace` | `data/work/pN/` | 项目工作区:uploads(只读)/ deliver / tmp / repos 四约定目录全在这 |
| `/home/dev/.claude` | `var/cc-home/pN/`(独立卷) | **CC 用户态锚点**:会话(jsonl 转录)、技能、agents、managed-settings.json 整套——项目级管理面 |
| `/tmp` | 不挂,容器 ephemeral | 沙箱内临时物,随容器走 |
| 其余一切 | 不存在 | 宿主 HOME、其他项目、docker.sock、密钥文件:容器里根本没有 |

两个关键设计:

**a) `.claude` 用户态挂出来 = 「项目级 manage-settings 那一套」**
容器内 CC 的会话、技能、设置全部落在宿主 `var/cc-home/pN/`。收益:
- 会话持久跨容器重建(容器炸了 resume 照用,和现在宿主行为等价)
- 平台对每项目的 CC 状态可整体备份/迁移/审计/重置(一个目录就是一个项目的 CC 人格)
- managed-settings 项目级差异化:默认会话的全量权限、容器会话的收权策略,各管各的

**b) workspace 挂出来,但容器不知道全貌**
四约定目录对平台语义不变:deliver 交付物宿主直接读(oss-share 分享照旧)、uploads 进容器只读、repos 平台侧管理。容器内 CC 看到的文件树止于 `/workspace`,「项目之外还有平台、还有别的项目」这件事对它不存在。

### 2.4 消息流与平台能力接入(不变层逐条对账)

| 能力 | 现状 | 容器化后 |
|---|---|---|
| 消息流入 | IM/web → 平台管线 → prompt 组装 | 不变;分派时按项目 executor 锚选 backend |
| 消息流出 | stream-json stdout → 事件解析 → turn_event → 回推 | 不变;stdout 走 `docker exec` 管道回来,解析层无感 |
| 审批桥 | 容器内 bridge 进程 → HTTP 回宿主平台 `127.0.0.1:8300`(host 回环映射) | approvals UI/流程零变化 |
| 观测 | OTLP env 直打 | 不变;env 由平台注入 `docker exec -e` |
| 密钥 | credential 注册表 → env 注入 | 不变;**密钥永不进镜像/卷**,随 exec 会话注入,轮换即下次 exec 生效 |
| 模型路由 | 网关别名 + env(BASE_URL 指宿主回环) | 不变;容器经回环打到宿主 litellm |

### 2.5 调度多一层:docker exec 的具体形态

```
平台 ──▶ docker exec -i \
          -e ANTHROPIC_BASE_URL=http://host.docker.internal:4600 \   # 模型网关
          -e ZHIPU_API_KEY=... \                                       # 按需注入
          -e CLAUDE_CODE_...=... \                                     # 观测 8 键
          -w /workspace \
          open-go-work-p3 claude -p --input-format stream-json --output-format stream-json ...
```

常驻池语义保留:每个容器内一个池进程(和现在 `_PooledSession` 同构),`exec -i` 的 stdin 管道就是喂食通道。

### 2.6 安全边界(红线)

- 容器:无 docker.sock、非 host 网络(仅回环映射平台端口)、`cap_drop: [ALL]`、只读根文件系统(挂载点 + /tmp 除外)、mem/cpu 限额(compose deploy limits,rootless 手册已有实测参数)
- 默认会话:唯一 host 白名单,`projects.executor_backend` 落锚,迁移即失效护栏
- 探针与提示:backend probe 失败 → 「执行环境暂不可用:<原因>」——与「可观测体系暂不可用」同款交互(已验证的降级模式)

## 3. 演进路线

| 阶段 | 内容 | 验收 |
|---|---|---|
| P0 缝 | `ExecutorBackend` 抽象 + HostBackend 封装现状,全量走 HostBackend | 零行为变化,全回归绿 |
| P1 试点 | 镜像(node+CC+bridge)· compose 模板 · 挂载锚点 · DockerBackend;`demo-app` 项目切容器 | 消息流入/流出/审批/观测/交付全链路等体验;容器内看不到宿主 |
| P2 全量 | 其余项目切换;默认会话唯一 host 白名单;限额/探针/降级 UI;冷启动优化 | 全项目容器化,宿主只跑平台+默认会话 |
| P3 对外 | 对齐容器化路线既有定案:多租户计量、K8s 三触发器(单机资源顶到 70%/租户>10/要弹性伸缩) | 按路线图独立评审 |

## 4. 决策点(拍板即开工)

1. **容器生命周期**:常驻(消息即时响应,闲时 ~150MB/项目)vs 按需起停(闲时零占用,首消息冷启动 3-8s)。**建议:常驻 + 闲时 TTL(如 30 分钟)自动停,消息到达即醒。**
2. **`.claude` 锚点卷位**:与工作区同卷(`data/work/pN/.claude`,一卷一项目)vs 独立卷(`var/cc-home/pN/`,生命周期解耦:清工作区不丢会话人格)。**建议:独立卷——「工作区是耗材,CC 状态是资产」。**
3. **镜像内模型接入**:env 注入网关地址(与现状 credential 体系一致)vs 容器内独立登录。**建议:env 注入照旧,密钥零落盘。**
