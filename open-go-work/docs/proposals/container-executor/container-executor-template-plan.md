# 方案 · Compose 模板基座:AI 友好的执行面工厂

日期:2026-10-23 · 状态:提案 · 前序:`container-executor-plan.md`(双轨执行锚点,本篇是其 P1 的实现形态具体化)

## 0. 一句话

**平台只维护一份版本化 compose 模板;每个项目 = 模板 + env 实例化 + 可选 override;两个宿主锚点(workspace / cc-home)永恒不变——锚点之外,容器里加什么都行,模板随便升级,数据永不丢。**

## 1. 为什么模板是正解

| 不做模板 | 做模板 |
|---|---|
| 每项目手写 compose,漂移,改一处要改 N 处 | 一份 canonical 模板,N 份 env,升级=重渲染 |
| CC/平台想调执行环境 = 手工运维 | AI 走 override 通道 + 校验器,自助装修 |
| 换基座(加服务/换镜像)是大事 | 改模板 → 逐项目 recreate,数据卷不动 |

**AI 友好的真正含义**:不是 AI 有特权,而是**每个可变层都有 AI 可读写的标准接口 + 平台可校验的安全边界**。

## 2. 四层模型

```
L0  base 镜像          node + claude-code + 审批 bridge     平台管(就是你自己)
L1  compose 模板       挂载约定 · 网络 · 限额 · 探针          平台管,git 版本化
L2  项目 override      加服务/加 env/装包/加端口             AI 可写,校验器把关
─── 不可变锚点 ───     workspace · cc-home(宿主持有)        任何层都不许动
```

**铁律:挂载区(两个锚点)是所有层的公共不动点。** 模板怎么改版、override 怎么折腾、镜像怎么换,`/workspace` 和 `/home/dev/.claude` 的宿主落点不变——这就是「反正就 OK 嘛」的制度保障。

## 3. 目录布局

```
deploy/executor/                          # 仓库内,git 版本化
  template.dockerfile                     # L0:base 镜像配方
  compose.template.yml                    # L1:模板(标准 compose 语法 + ${VAR} 槽)
  TEMPLATE_VERSION                        # 语义化版本,渲染记录用
  validate.py                             # L2 校验器(compose config 解析 + 白名单)

var/executor/pN/                          # 宿主实例区(平台生成,gitignore)
  .env                                    # 变量槽实例化:WORKSPACE=/…/data/work/pN 等
  docker-compose.yml                      # 渲染产物(= template + env 解析结果,只读)
  override.yml                            # L2:项目个性(AI/用户写,平台不覆盖)
  render.json                             # 用了哪个 TEMPLATE_VERSION + override 指纹

var/cc-home/pN/                           # 锚点1:CC 用户态(独立卷)
data/work/pN/                             # 锚点2:工作区
```

## 4. 模板本体(compose 原生变量,零模板引擎)

用 **compose 自带 `${VAR}` 插值 + `--env-file`**——标准语法 AI 全熟、零自研依赖、`docker compose config` 原生可校验:

```yaml
# compose.template.yml(示意)
services:
  executor:
    build: { context: .., dockerfile: template.dockerfile }
    image: open-go-work-executor:${TAG:-stable}
    container_name: open-go-work-p${PROJECT_ID}
    working_dir: /workspace
    command: ["sleep", "infinity"]          # 常驻空转,CC 由 docker exec 拉起
    environment:
      - BRIDGE_URL=${BRIDGE_URL}            # 审批回宿主平台的回环映射
    volumes:
      - ${WORKSPACE}:/workspace              # 项目本身,整体 rw(uploads 子目录不再单挂)
      - ${CC_HOME}:/home/dev/.claude
    mem_limit: ${MEM_LIMIT:-768m}
    cpus: ${CPUS:-1.0}
    cap_drop: [ALL]
    read_only: true
    tmpfs: [/tmp:size=256m]
    ports: ["127.0.0.1:${RPORT}:3000"]     # 预留项目自启服务(如 GenUI 预览)
```

变量槽就 8 个左右:`PROJECT_ID / WORKSPACE / CC_HOME / MEM_LIMIT / CPUS / TAG / BRIDGE_URL / RPORT`。少即是 AI 友好。

## 5. L2 override:AI 自助装修 + 校验器把关

**通道**:override 文件写进**工作区**(容器内 CC 看得见、改得动),平台侧持有权威副本:

```
容器内 CC 写  /workspace/executor/override.yml(建议)
     ↓ 平台 API:POST /api/projects/{id}/executor  {action: "apply"}
     ↓ validate.py 校验(compose config 解析 + 白名单)
     ↓ 合并渲染 → docker compose up -d(重建容器,锚点不动)
```

**校验器白名单(安全边界,挡在 apply 前)**:

| 检查 | 规则 |
|---|---|
| 挂载 | 只许引用两个锚点内的子路径;宿主其他路径一律拒 |
| 网络 | 禁 `network_mode: host`、禁新网段暴露公网;仅许回环映射 |
| 特权 | 禁 `privileged`、禁 `cap_add`(除白名单如 `NET_RAW`)、禁 `pid: host` |
| 危险物 | 禁 docker.sock 挂载、禁 `/var/run` 挂载、禁宿主 SSH/key 路径 |
| 资源 | override 只许调低限额,不许调高(上限在模板) |

校验失败的报错文案写给 AI 看(说明哪条规则、怎么改)——**校验器本身就是 AI 的使用说明书**。

## 6. 模板升级链

```
改 template + bump TEMPLATE_VERSION
  → 平台扫 var/executor/*/render.json,列出待升级项目 + docker compose config diff
  → 逐项目:render → recreate(锚点数据不动,CC 池进程重起,会话 resume)
  → 回滚 = 降 TEMPLATE_VERSION 重渲染(数据锚点没动,天然可回滚)
```

## 7. API 面(平台层暴露,全走既有 admin 鉴权)

| 端点 | 动作 |
|---|---|
| `POST /executor {action: render|up|down|apply}` | 渲染/起/停/应用 override |
| `GET /executor` | 状态:容器健康、模板版本、override 指纹、资源占用 |
| `GET /executor/template` | 当前模板+版本(dashboard 展示 diff 用) |

探针失败 → 「执行环境暂不可用:<原因>」(与可观测同款降级交互)。

## 8. 与前案的衔接

前案(双轨执行锚点)的 P1「镜像+compose 模板+挂载锚点」= **本方案的全部**。落地顺序:

1. 先落 L1 模板 + `.env` 实例化 + render/up/down(demo-app 项目试点)
2. 再开 L2 override 通道 + 校验器(AI 自助,先白名单从严)
3. L0 镜像演进(装包需求多了再考虑项目自叠 layer:`FROM open-go-work-executor`)

## 9. 决策点(≤3)

1. **override 的权威位置**:工作区 `executor/override.yml`(容器内可写,所见即所得)vs 仅 API 提交(平台存)。**建议:工作区文件为准,API 只触发校验+apply**——CC 体验最顺,git 时代思维。
2. **首次落地范围**:连 L2 override 一起上 vs 只上 L1(override 二期)。**建议:一起上**——校验器就 100 来行,而「AI 能装修」正是这个方案的灵魂。
3. **`RPORT` 预留服务端口**要不要一期就开(容器内 CC 可起 Web 服务供预览,如 GenUI 沙箱升级版)。**建议:一期只预留不启用**,避免端口管理摊子铺大。
