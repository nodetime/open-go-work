# ADR-004:CC 长驻会话——stdin 流式多轮与空闲回收

- 日期:2026-10-07
- 状态:已定案(待实施)
- 关联:ADR-001(turn_event 事件表)、ADR-003(防腐层与降级链纪律)
- 参考调研:[官方 headless 文档](https://code.claude.com/docs/en/headless)、
  [pi-claude-supervisor](https://pi.dev)(同模式生产项目)、
  GitHub headless 多轮 discussion(mkfifo/named pipe 模式)
- 前提实测:2026-10-07 本机 CC 2.1.289 spike,五项语义全部钉死(见 §1.2)

## 1. 背景

### 1.1 现状之痛:一轮一进程

`ClaudeCliRunner` 目前每轮 `claude -p <prompt> --resume <sid>` 起一个
一次性进程——会话接续靠 session_id 链,上下文在,但体验是"回合制":

- **冷启动每轮重付**:node 起进程 + session 重载 + hooks/plugin 装载,
  每条消息 2~5s 起步开销;
- **轮中不可插话**:用户消息只能在上一轮完全结算后进入——连发两条
  就是两轮硬排队,数字员工"听不见"过程中说的话;
- **Web 同会话并发会分叉**:两个 `/api/chat` 同 sid 并发,两个进程
  `--resume` 同一 session 文件——上游转录竞争,现有架构未设防
  (微信链靠 SenderLanes 串行躲过,Web 链裸奔);
- **Orca 对照**:它跑交互式 claude + PTY,进程天然长驻,手机只是
  终端皮——所以它有"原生 CC 体验"。我们要 headless 拿到同样体验,
  通道就是 `--input-format stream-json`。

### 1.2 前提实验(2.1.289 实测,结论全部 ✓)

| # | 语义点 | 实测结果 |
|---|---|---|
| T0 | 长驻进程:`claude -p --input-format stream-json --output-format stream-json --verbose`,stdin 保持打开,喂 `{"type":"user","message":{"role":"user","content":"…"}}` 一行 | result 事件后**进程不退**,等下一条 |
| T1 | 同进程第二轮问暗号 | **记得**(上下文保持),session_id 不变 |
| T2 | SIGTERM | 退出码 **143**,优雅回收 |
| T3 | 回收后 one-shot `--resume <sid>` 重起 | **暗号还在**,上下文无损 |
| T4 | 第一轮进行中插话第二条 | **排队不打断**:第一轮完整跑完,插话作为下一轮立即处理,进程仍活 |

关键事实:**stdout 事件流格式与现状完全相同**(stream-json JSONL),
现有 `_consume`/recorder/turn_event/watcher/前端时间线管线 100% 复用。

### 1.3 需求定位:"学一半"

用户判断(2026-10-07):不做 Orca 式全双工终端,学它的长驻语义,
**30 分钟无消息暂停双向通道**——即空闲 TTL 回收,下次消息
`--resume` 无损重起(T2+T3 已证明此链路成立)。

## 2. 目标

- G1 低延迟:活跃会话免每轮冷启动,消息进 stdin 即刻开始处理;
- G2 可插话:轮中来的用户消息不丢、不拒,排队成为下一轮(T4 语义);
- G3 资源受控:空闲进程 30min 自动回收;池有上限;优雅停机全池收口;
- G4 可回滚:env 一键关,回到现状 one-shot 路径,代码保留不删。

非目标(Phase 1 明确不做):
- 打断进行中的轮(原生 CC 的 Esc / SDK `interrupt()`)——排队语义
  对 IM 场景恰好正确,打断留 Phase 2 评估;
- 前端暴露"排队中"状态——先靠现有 executing 轮渲染兜住。

## 3. 决策

### D1 路线:长驻进程池(per cc_session_id),首见会话仍走 one-shot

- 池 key = `cc_session_id`;每个 key 至多一个活进程(**单写者原则**,
  治好 Web 并发分叉);
- `session_id=None`(首见会话)走现状 one-shot——首轮本就要付冷启动,
  且 `--resume` 对不存在的会话无意义;one-shot 拿到 sid 落库后,
  第二轮起进池;
- 降级自动:池进程首喂即失败(stdin 报错/进程立即退出,多半是
  CC 升级改了输入协议)→ 记 ERROR,**本次自动降级 one-shot 重跑**,
  用户无感(ADR-003 降级链纪律的延续:增强通道失败不阻塞执行)。

### D2 run() 语义映射:写 stdin + FIFO 等 result

进程包装器(`_PooledSession`)维护:

```
等待队列: deque[PendingTurn]     # PendingTurn = {future, recorder, prompt}
reader 任务: 读 stdout JSONL 常驻循环
             ├── 事件行 → _consume(line, current_recorder)   # 现有逻辑不动
             ├── result 行 → 队首 future.set_result(ev);current_recorder ← 队列次首
             └── EOF/崩溃   → 全部 future.set_exception;池清除
```

- `run()` 找到/起出池进程后:锁内 push future + 写 stdin(原子),
  `await future`(带 per-run deadline);
- 顺序正确性来自 CC 的 FIFO 处理(T4 实证:排队、按序、不丢);
- recorder 路由:轮边界 = result;队首的 recorder 就是 current_recorder,
  user/assistant 事件落对轮——turn_event 账本语义与现状逐轮一致。

### D3 argv 指纹:进程参数变了就换进程

长驻进程的 `--model/--permission-mode/--plugin-dir`/cwd 是**进程生命周期
固定的**,而 `run()` 每轮都可能带不同参数。对策:

- 每次入池登记指纹 `(cwd, model_argv, permission_mode, plugin_dirs)`;
- `run()` 计算期望指纹,与池中进程不一致:
  - 进程空闲 → SIGTERM 回收,按新指纹重起;
  - 进程忙 → **等当前轮 result 后回收重起**(排队代价 < 数据竞争代价)。
    换模型/换包是稀有事件,等待可接受;
- **绝不**让两个进程同时写同一 session 文件——宁可慢,不可分叉。

### D4 空闲回收:30min TTL + 池上限 + 优雅停机三重收口

- `WXROT_CC_IDLE_TTL`(默认 1800s):后台 sweeper 每 60s 扫池,
  空闲(无 in-flight 轮)且 last_result 后超 TTL → SIGTERM →
  wait 15s → kill 兜底 → 出池。下次消息 `--resume` 重起,无损(T3);
- `WXROT_CC_POOL_MAX`(默认 6):超限按"最久空闲"回收——内存护栏
  (每 CC 进程数百 MB,node 常驻不是免费的);
- 优雅停机:lifespan finally → `runner.close_pool()`,配合现有
  `--timeout-graceful-shutdown 120`,**不再依赖"重启杀进程"**——
  正在跑的轮给足排干窗口,重启杀轮双保险(main.py 启动补告)的
  触发面进一步收窄。

### D5 崩溃恢复:进程死了,下次 run 自然重起

- reader 见 stdout EOF 或进程非零退出:全部 pending future 报
  `ClaudeExecutionError`(带尾部 stderr,沿用 ERR_BUF_CAP/排干纪律),
  进程出池;
- 在途轮的失败走现有失败分级:带 sid 失败 → 降级新会话重跑一次
  (run() 顶层语义不变);排队中(尚未开跑)的轮同样报错——
  调用方(SenderLanes/web)的失败路径已就绪;
- **不自愈重试在途轮**:与现状纪律一致(重跑是 run() 的事,不是池的事)。

### D6 超时:等待 result 超时 → 回收整个进程

per-run deadline 沿用 `claude_timeout`(默认 4h)。长驻模式下超时 =
`asyncio.wait_for(future)` 到点:

- SIGTERM 该进程(打断当前轮)→ wait 15s → kill 兜底 → 出池;
- 同池排队中的其他 future 一并唤醒,报
  `ClaudeExecutionError("进程因前轮超时被回收,请重发")`;
- 下次 run 重起进程——超时是异常路径,牺牲长驻换确定性,值得。

### D7 急停(abort):SIGTERM 全池

`/api/abort` → `abort_active()` 语义扩展:杀 one-shot 活进程(现状)
+ SIGTERM 全池进程。急停后池为空,下次消息按 `--resume` 重起——
"急停"与"空闲回收"殊途同归,都落在无损重起上。

### D8 开关与灰度:env 一键回退

- `WXROT_CC_PERSISTENT`(默认 `1`):`0` 时池完全旁路,走现状
  one-shot 路径——**回滚 = 改一个 env 重启**,两条代码路径并存;
- 默认开:单人部署系统,watcher/turn_event/前端全复用,风险面
  收敛在 runner 单文件;出问题秒关。

### D9 插话语义:排队(与 SenderLanes 同构),不做打断

T4 实证 CC 的轮中插话 = 排队。这与微信链 SenderLanes 的 FIFO 串行
语义**天然一致**——用户连发两条 = 先干完第一件再干第二件,不丢、
不乱序。原生 CC 的"打断"是终端交互特权,IM 场景排队反而更对。
(Phase 2 若要打断:评估 SDK `interrupt()` 或 SIGINT 的 headless 语义,
不进本期。)

## 4. 与现状的接缝

| 层 | 改动 |
|---|---|
| `infrastructure/claude_runner.py` | **唯一主战场**:+`_PooledSession`(进程包装、FIFO 配对、reader)、+池与 sweeper、`_exec` 拆出可复用的 argv/env 组装;`_consume`/`_redact`/`_cap_payload`/失败分级**零改动** |
| `config.py` | +`cc_persistent: bool`、`cc_idle_ttl_sec: int`、`cc_pool_max: int` |
| `main.py` | lifespan finally + `close_pool()`(优雅停机接线) |
| application/api/web | **零改动**——run() 端口签名与 ClaudeResult 契约不变 |
| watcher / turn_event / 前端 | **零改动**——stdout 事件流格式相同;hook→nudge 链照常(进程活着,hook 照常触发,Workflow 秒级唤醒不受影响) |

防腐纪律(ADR-003)延续:CC 的 stdin/stdout 协议细节**只出现在
claude_runner.py**,不渗入任何上层。

## 5. 风险与对策

| 风险 | 对策 |
|---|---|
| CC 升级改 stdin 输入协议 | input-format stream-json 是 Agent SDK 同款**公开文档化接口**(SDK/VS Code 扩展都走它),比 journal 文件格式稳定一个量级;且 D1 首喂失败自动降级 one-shot,升级破坏的表现 = 回到现状体验,不宕机 |
| 内存无界(node 常驻) | D4 三重收口:TTL/池上限/优雅停机 |
| 多实例写同一 session 文件 | 池是唯一起进程处,单写者原则(D1/D3);忙时换指纹宁可排队不分叉 |
| 队列饿死(前轮 4h,后轮干等) | 现状 SenderLanes 同语义(串行 lane),无回归;busy_ack 照发;Web 链同步等待行为与现状一致 |
| 僵尸进程(SIGTERM 不退) | wait 15s → kill -9 兜底,统一在 `_PooledSession.close()` |
| stdin 写失败(管道断) | 捕 BrokenPipeError → 报 ClaudeExecutionError → 池清除 → 本次降级 one-shot(D1 同路径) |

## 6. 迁移路径

- **Phase 1(本 ADR)**:池 + FIFO 配对 + TTL/上限/停机收口 + env 开关;
  单测(fake 长驻进程:排队/崩溃/超时/指纹切换/EOF)+ 现有 365 测回归
  + playwright e2e(发两条消息验证时间线与回复);
- **Phase 2(可选,另行评估)**:排队状态前端可见("第 N 位");
  SDK interrupt() 打断语义;`CLAUDE_CODE_RESUME_INTERRUPTED_TURN`
  (官方文档记载的续跑被中断轮能力)用于急停后无损接续。

## 7. 回滚

`WXROT_CC_PERSISTENT=0` + `systemctl --user restart wx-rot-cc`。
池代码不删,one-shot 路径是现状原样,无数据迁移,无 schema 变更。

## 8. 测试策略

- 单测:`_PooledSession` 用 fake 进程(reader 可注入假 stdout 流)覆盖:
  FIFO 配对顺序、崩溃时 future 全唤醒、超时回收清池、指纹不一致重起、
  TTL sweeper 回收空闲进程;
- 集成:现有 test_api_sessions / process_message 全绿(端口契约不变);
- e2e:真 CLI 起池,同会话连发两条(验证排队与上下文),改模型(验证
  指纹重起),等 TTL(验证回收+重起)——对齐本 ADR §1.2 的 T0~T4。
