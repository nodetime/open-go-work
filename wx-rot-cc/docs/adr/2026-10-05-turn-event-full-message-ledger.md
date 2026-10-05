# ADR-001:全量消息事件表 turn_event——中间过程落库与回执外键闭环

- 日期:2026-10-05
- 状态:已实施(同日三刀完成;时间对齐退役为 legacy 专属)
- 范围:apps/server(runner/仓储/API)+ apps/web(对话页)
- 关联:`delivery-v2` 方案(交付回执,已上线)、本文取代其时间对齐机制
- 前置调研:Codex 桌面端交互、HumanLayer 2026-09 发布说明、SQLite json1 文档

## 1. 背景

### 1.1 消息现存两本账,各缺一半

| 维度 | CC 转录(jsonl 文件) | message 流水(SQLite) |
|---|---|---|
| 内容 | 全量:user/assistant 文本、thinking、**tool_use/tool_result** | 业务摘要:in/out 两条 |
| 可查询性 | 无(文件遍历) | 有(SQL + 索引) |
| 外键关联 | 无 | 有(record_id 链 delivery) |
| 消费方 | 对话页历史(`read_history`) | 消息流水页、交付回执 |

对话页读转录、回执挂流水——**两本账之间没有任何关联键**。

### 1.2 缝合处靠"时间对齐",一天三次事故(2026-10-05 实录)

1. 回执时间差 8 小时:UTC 裸值直出(用户截图抓出);
2. 注入 deliveries 触发响应模型校验 500,**对话页历史整体消失**(用户刷新发现);
3. 一次回复对齐到 2 条流水(±180s 窗口重叠,`deliveries=2`)。

时间对齐的不可靠不是实现 bug,是**架构缺陷**:两本账没有公共键,任何缝合手段都是猜。

### 1.3 中间过程不可见

对话页只渲染转录里的 user/assistant 文本;AI 每轮读了哪些文件、跑了什么命令、
改了什么,全部不可见。排查"它到底干了什么"只能登服务器翻 jsonl。

### 1.4 行业基准

Codex 桌面端、ChatGPT Work、Claude Mac 新 UI、HumanLayer(2026-09 发布说明原文:
"tool-call runs collapse into expandable 'Worked for Ns' blocks")——
**轮次折叠 + 步骤时间线**已是 Agent 界面共识;平铺工具调用是被社区证伪的反面模式。

## 2. 目标

- **G1 全量消息落库**:每次 AI 工作的完整事件流(文本/思考/工具调用/工具结果)
  实时进 SQLite,单账本、可查询、可分页。
- **G2 回执外键闭环**:交付回执(delivery)与消息事件用外键强关联,
  **彻底废弃时间对齐**(该机制仅保留服务 legacy 历史会话)。
- **G3 中间过程可视**:对话页每轮一个折叠条(`N 个步骤 · 用时`),
  展开见步骤时间线,每步可看 payload 原文。
- **G4 零迁移**:新表新链路,历史会话走原转录路径不动;微信/Web 行为无感知变化。

非目标:不做事件流的实时推送(WebSocket)——首版轮询/加载即可;
不改 message 流水表的业务语义(它继续做 in/out 业务账)。

## 3. 系统原理

### 3.1 捕获:stream-json 事件流

CC 的 headless 模式支持 `--output-format stream-json --verbose`:子进程 stdout
**逐行输出完整事件**(每行一个 JSON),替代现 `--output-format json` 的"憋到最后"。

事件类型(消费的全部):

```
{"type":"system",  …}                                  # init,忽略或记首行
{"type":"assistant","message":{"content":[
    {"type":"text","text":"…"},
    {"type":"thinking",…},
    {"type":"tool_use","name":"Read","input":{…}}]}}    # 一行可含多块,拆条落库
{"type":"user","message":{"content":[
    {"type":"tool_result","content":"…"}]}}             # 工具结果
{"type":"result","result":"…","session_id":"…",…}      # 终态:替代现整体解析
```

关键性质:**落库时机发生在 runner 手里**——此刻业务 session_id、消息流水
占位 id(sending)全部在上下文中,外键在写入瞬间即闭环,无需事后缝合。

### 3.2 存储:SQLite 无 JSONB 的解法

SQLite 无 JSONB 类型,本方案的查询模式也不需要它:

- 唯一查询形态:`WHERE session_id=? ORDER BY seq`(B-tree 索引完美覆盖);
  JSONB 的 GIN 索引能力在此无收益。
- 原始事件存 `payload TEXT`(JSON 字符串,零转换);
  真需按内容查时 SQLite **内置 json1**(`json_extract(payload,'$.…')`)随时可用。
- **热字段提升为普通列**(`kind/tool/text`):列表渲染与过滤不解析 JSON,
  payload 只在"查看原始"时消费。

### 3.3 回执闭环链

```
turn_event.outbound_id ──→ message.id(流水出站行,sending 占位)
                              └─→ message_delivery.record_id(交付回执)
```

对话页取事件时一次 join 出徽标数据;微信回复有 ilink 回执,Web 回复
outbound 流水行无回执 → 前端无徽标——**徽标有无本身就是"是否走 IM"的事实**,
不再有任何推断。

## 4. 改造方案

### 4.1 捕获层(infrastructure/claude_runner.py)

- `_exec` 的 argv 基础行:`--output-format json` → `stream-json --verbose`;
- stdout 消费改逐行读取:asyncio 流式 readline,每行 JSON 解析后
  经注入的 `TurnEventSink`(Protocol)落库;解析失败行跳过并计数(不中断);
- `type:result` 行替代原整体 JSON 解析(取 result/session_id/cost);
- 超时/降级重跑语义原样保留(kill 后已落库的事件保留,重跑产生新 turn_no)。

### 4.2 存储层(infrastructure/repositories.py)

```sql
CREATE TABLE turn_event (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  INTEGER NOT NULL,      -- 业务会话
  turn_no     INTEGER NOT NULL,      -- 轮号(user 事件边界递增)
  seq         INTEGER NOT NULL,      -- 会话内全局顺序
  kind        TEXT NOT NULL,         -- text/thinking/tool_use/tool_result/result
  tool        TEXT DEFAULT '',       -- 工具名(提升列)
  text        TEXT DEFAULT '',       -- 显示正文(摘要/截断)
  payload     TEXT NOT NULL,         -- 原始事件 JSON(全量)
  outbound_id INTEGER,               -- 关联流水出站行(回执链)
  created_at  TIMESTAMP DEFAULT (datetime('now')),
  UNIQUE(session_id, seq)            -- 幂等:重放/补写不重复
);
CREATE INDEX ix_te_session ON turn_event(session_id, seq);
```

写入接口:`TurnEventStore`(Protocol,ports.py):`append(session_id, turn_no, seq,
kind, tool, text, payload)` 与 `backfill_outbound(session_id, outbound_id)`
(最终 text 事件落流水后回填)。

### 4.3 查询层(api/routes.py)

- `GET /api/sessions/{id}/events?before_seq=&limit=`:seq 倒序分页,
  返回事件 + 轮次分组所需字段 + 末轮 deliveries(join 流水/回执一次完成);
- 旧 `/history` 端点保留,仅服务无 turn_event 的 legacy 会话。

### 4.4 展示层(apps/web ChatPage)

- Turn 结构扩展:`steps[]`(折叠态默认收起)+ steps 摘要条
  `▸ ⚙️ N 个步骤 · Xs`;
- 步骤行:`图标 + 人话摘要`(tool 名 + 关键入参前 60 字),点击展开 payload 原文;
- 徽标:assistant 末轮带 deliveries(外键),渲染规则与现消息页一致。

### 4.5 实施切分

| 刀 | 内容 | 验收 |
|---|---|---|
| 1 | runner stream-json + turn_event 落库 + outbound_id 回填 | 真实任务跑完,表内事件齐全且可 join 出回执 |
| 2 | events API + 对话页折叠 UI | 展开见步骤摘要/原文;微信回复带徽标 |
| 3 | legacy 分流 + 时间对齐退出主路径 | 新会话请求零经过 `_attach_im_deliveries` |

## 5. 决策要点(备选与否决理由)

- **D1 捕获通道:stream-json**(而非 hooks / jsonl 文件监听)
  - hooks:事件覆盖不全(无 assistant 文本/思考),且是外部进程模型,延迟与丢失不可控;
  - jsonl 监听:事后同步,仍需对齐;文件被 CC 自身改写(bookkeeping)时序不可靠;
  - stream-json:官方维护的进程内协议(2.1.288 刚修复其 skill-fork 流式缺陷),
    边执行边落,写入时刻持有全部上下文。**胜出。**
- **D2 新表 turn_event**(而非扩展 message 流水表)
  - 流水是业务账(in/out 两条/轮),事件是过程账(20+ 条/轮)——粒度差一个量级,
    混表将使消息页查询与统计全面退化;且流水表有既存消费方,零迁移原则下不动它。
- **D3 payload 存 TEXT + 热字段提升列**(而非纯 JSON 文档式存储)
  - 查询模式唯一且已索引覆盖;提升列让 99% 渲染路径不解析 JSON;
    json1 兜底按需查询。SQLite 场景下这是"代价最小且无功能损失"的组合。
- **D4 outbound_id 由 runner 回填**(而非查询时对齐)
  - 写入时刻上下文最全,零推断;查询侧只做 join。对齐逻辑彻底退出。
- **D5 legacy 双轨**(而非一次性迁移历史 jsonl 入库)
  - 历史转录格式随 CC 版本漂移,回填解析成本高、收益低(老会话只读不增量);
    新会话自然全量,双轨在刀三以"有 events 用 events"分流,代码路径清晰。
- **D6 幂等键 UNIQUE(session_id, seq)**(而非仅自增主键)
  - 崩溃重放/补写场景(AppendOnly)天然去重;seq 由 runner 内存计数器分配,
    单会话内单调,与转录全局顺序一致性由写入顺序保证。

## 6. 后果

**正向**
- 中间过程全量可查:排查"AI 干了什么"从登服务器翻文件变成界面点开;
- 回执链零推断:三次事故类问题(时区/对齐/重叠)从架构上绝迹;
- 事件表天然是 usage/审计的未来数据源(每步成本、工具热度统计可后衍)。

**负向与风险**
- runner 复杂度上升:stream-json 行解析替代整体 JSON,需覆盖 resume/超时/
  降级重跑四条路径的实测(刀一验收项);
- 磁盘增长:payload 全量保真(Bash 大输出几十 KB/条),按当前会话量
  估算月增 <100MB,可接受;后续可加保留策略(如 90 天归档);
- 双轨期维护面:legacy 对齐代码存活至刀三,期间新会话不走旧路径,无交叉风险。

## 7. 验收标准

1. 刀一:发一条真实微信任务,`turn_event` 表内该会话事件完整
   (text/thinking/tool_use/tool_result 齐全),末轮 `outbound_id` 可 join 出
   `message_delivery` 的 ilink 回执;
2. 刀二:对话页该轮显示折叠条,展开见每步摘要与 payload;徽标正确;
3. 刀三:新会话请求链路中 `_attach_im_deliveries` 不再被执行(日志断言);
4. 全量:pytest/ruff/mypy 绿,微信与 Web 现有行为无回归。

---
*本 ADR 由 2026-10-05 三次线上事故与 delivery-v2 实施经验催生;
口号:别猜,查表。*
