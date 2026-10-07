# ADR-003:Workflow 外化——防腐层、双通道与降级链

- 日期:2026-10-07
- 状态:已定案(一期待实施)
- 调研报告(永久链):https://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261007/workflow-externalization-report
  (四方案对比:Agent-Monitor / claude-studio / Mohano / Claude.Orchestrator,及三条技术路线)
- 关联:ADR-001(turn_event 事件表)、ADR-002(三流:deliver/ 是战报出口)
- 前提实测:headless `claude -p` 自带 Workflow 工具(2026-10-07 本机验证);
  运行产物落盘且位置可推导(`~/.claude/projects/<cwd 哈希>/<cc_session_id>/`)

## 1. 背景

Workflow(多代理编排)是 CC 的高价值能力,foundation-audit 战役(10 维度
并行审查 + 对抗复核)已实证其战力,但过程对管理台完全不可见——journal、
快照、子代理 transcript 都躺在 `~/.claude/` 里,用户只能等终态。

同时必须直面的现实:**CC 处于高速演进期**(2.1.x → 2.2.x 数日一版),
产物格式(journal 记录结构、快照 schema、hooks 机制)**没有任何契约保证**。
今天实测的 `journal.jsonl`(launched/started{agentId,label,phase}/result)
只是"当前版本的事实",不是"永远的事实"。

因此本决策的核心不是"怎么读文件",而是:**在持续变化的上游与自己的
系统之间,划一条什么样的边界**。

## 2. 目标

- G1 可见:战役发起后,管理台时间线实时长出编排过程(phase/agent/findings);
- G2 可靠:外化层的任何失败**绝不阻塞数字员工执行**——外化是增强,不是依赖;
- G3 抗变:CC 升级改了产物格式,修复成本收敛在**单个适配器文件**;
- G4 可溯:编排事件入库(turn_event),事后可回放,与对话事件同一真相源。

## 3. 决策

### D1 路线:读产物为主 + hooks 推送为辅(混合),自建编排引擎否决

- **B 路线(读落盘产物)**为主:零侵入,journal 即上游真相的快照,轮询 2s;
- **A 路线(hooks 推送)**为辅:PostToolUse → POST 本机 webhook,秒级提示;
  接收端就是 wx-rot-cc 自己(`/api/internal/workflow-events`,仅回环),
  **不引入第二套面板服务**(Agent-Monitor/Mohano 是独立部署,我们是内建);
- **C 路线(自建编排器)**否决:headless 实测自带 Workflow,resume/phases/
  schema 全有,自建等于放弃红利重造轮子。

### D2 防腐层:WorkflowAdapter 协议隔离 CC 格式

CC 的文件格式**只允许出现在一个文件里**
(`infrastructure/claude_code_journal.py`),不许渗入 application/api/web:

```
application/ports.py:
  class WorkflowAdapter(Protocol):
      """CC 编排产物 → 统一编排事件流。实现必须无状态、可重入。"""
      def locate(self, project_cwd: str, cc_session_id: str) -> Path | None: ...
      def events(self, run_dir: Path, *, since: int = 0) -> list[WorkflowEvent]: ...

  @dataclass(frozen=True)
  class WorkflowEvent:
      kind: str            # phase | agent_started | agent_result | run_status
      run_id: str
      label: str           # agent label / phase title
      phase: str
      status: str          # running | done | failed | killed
      payload: str         # 原始 JSON(保真,见 D4)
      adapter_version: str  # 解析它的适配器版本
```

统一事件是**我们自己的稳定契约**;UI 与存储只认它。CC 明天改 journal
结构,改的只是 adapter 里的一段解析,下游零感知。

### D3 事件即真相:编排事件入 turn_event,UI 只消费自己的表

Watcher(adapter 的调用方)把 WorkflowEvent 翻译成 turn_event(项目会话
的专属轮),前端时间线渲染 workflow 轮卡片(phase 进度条 + agent 网格 +
findings 流)。**Web 永不直接读 `~/.claude/`**——它只见 turn_event,
这是 ADR-001 已验证的展示层单一来源原则的延续。

### D4 变化性对策:payload 保真 + 版本指纹 + 升级自检

- **payload 存原始 JSON** + `adapter_version` 字段:将来格式变了,老数据
  仍可按旧版渲染,不做有损转译(与 ADR-001"全量保真"同一纪律);
- **版本指纹**:adapter 声明它认识的格式特征(现版本 journal 的 key 带
  `v2:` 前缀);遇到不认识的版本 → 记 warning + 尽力解析,**绝不抛异常**
  阻断(见 D5);
- **升级自检**:CC 版本安装后(cc_version_service 已有钩子)自动跑一次
  最小 workflow(2 个 agent),断言 adapter 可解析——把"CC 变了"从
  线上事故变成升级时点的显式检查。

### D5 降级链:外化永不阻塞执行

```
理想态:adapter 解析 journal → 时间线编排卡片
  ↓ adapter 不可用(目录未出现/格式不识/解析异常)
降级一:stream-json 里 Workflow 工具调用事件本就落 turn_event
        (工具轮卡片,只有起止没有内部进度)——已有能力,零成本兜底
  ↓ 连 Workflow 都没被 CC 采用
常态:普通对话轮,一切如旧
```

Watcher 任何异常 `_quietly` 吞掉记日志(与 recorder 同纪律);hooks
通道挂了只影响秒级实时,轮询通道独立存活;两通道互为冗余而以
journal(文件)为准——hooks 丢失可补,journal 丢了才真丢。

### D6 交付闭环(三流)

终态后:journal 的 result 全量汇总 → `deliver/<战役名>-report.md` →
oss-share `--forever` 永久链 → 微信推送链接。战报出口走 ADR-002 既定
管道,不新开通道。

### D7 发起:语义路由,不新造入口

不添加独立"编排"入口;在消息路由层识别并行意图(显式 `/workflow`
指令,或"多维度/并行/战役"语义 + 任务规模判断),由 CC 在执行时自主
决定是否用 Workflow 工具——**编排决策留给模型**,系统只负责可见性。

## 4. 决策要点(备选与否决)

- **否决:Web 直读 `~/.claude/` 文件**——路径推导、格式解析、权限全埋进
  前端,CC 一变三处崩;防腐层(D2)是抽象的落点。
- **否决:编排事件独立建表**——turn_event 已有 seq/轮次/外键/分页,另起
  炉灶重造展示层;战役轮只是"特殊 kind 的轮"。
- **否决:独立监控面板(旁挂系统)**——两张皮,重造事件表与时间线;
  战役应发生在数字员工的会话里、长在时间线上。
- **hooks 只做辅通道**——hooks 机制本身也在演进(CC 的 hooks 配置格式
  变过),把它当唯一真相源等于把地基建在流沙上。

## 5. 实现概览(一期)

```
application/ports.py            WorkflowAdapter 协议 + WorkflowEvent
infrastructure/claude_code_journal.py  唯一触碰 CC 格式的文件(防腐层)
infrastructure/workflow_watcher.py     轮询 tail + 事件入 turn_event + 终态汇总落 deliver/
api/routes.py                   GET /api/sessions/{id}/turns 不变(数据已在事件表)
web/ChatPage.tsx                workflow 轮渲染分支(phase 条 + agent 网格)
```

二期:hooks webhook(辅通道)+ 战役发起表单 + resume 按钮(读
scripts/ 存档,编辑后重跑,缓存语义 CC 原生已有)。

## 6. 后果

**正向**:战役过程从黑盒变白盒;CC 格式演进被防腐层吸收;外化层故障
降级不炸执行;战报自动走三流交付。

**负向与风险**:2s 轮询有少量 IO 开销(单目录 tail,可忽略);hooks
配置写入项目 `.claude/settings.json` 属 CC 配置面,需白名单锁本机;
adapter 对未发布格式的"尽力解析"可能产出半结构化卡片(降级链兜住
下限,不兜上限)。

## 7. 验收

1. 发起一场多 agent 战役,时间线实时长出 phase 条与 agent 网格,
   终态出 deliver/ 报告永久链并推微信;
2. 删掉/改名产物目录(模拟 CC 变格式):执行不受影响,时间线退化为
   工具轮卡片,日志有 warning,无异常抛出;
3. journal 人工注入未知版本字段:adapter 不炸,事件尽力入库,
   adapter_version 标记;
4. 升级 CC 后跑自检 workflow,adapter 断言通过。

---
*由 2026-10-07 用户拍板催生:先调研(GitHub 四方案)后定案;
"CC 一直在变化中"是本 ADR 的第一性约束——边界比功能重要。*
