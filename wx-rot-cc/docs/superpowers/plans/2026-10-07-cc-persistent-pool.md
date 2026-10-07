# CC 长驻会话进程池(ADR-004 Phase 1)Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `ClaudeCliRunner` 增加长驻进程池(per cc_session_id),活跃会话免冷启动、轮中插话排队,30min 空闲自动回收,env 一键回退。

**Architecture:** stdout 事件流与现状同格式,`_consume`/recorder/turn_event 全复用;新增 `_PooledSession`(进程包装 + FIFO result 配对 + reader 常驻循环)与 runner 持有的池/sweeper;首见会话(session_id=None)仍走 one-shot,带 sid 的 run() 分流进池。

**Tech Stack:** Python 3.12 asyncio subprocess,pytest;无新依赖。

**Spec:** `docs/adr/2026-10-07-cc-persistent-session.md`(ADR-004;D1~D9 决策与理由以它为准)

## Global Constraints

- 改动收敛:协议细节(stdin JSON 行、stream-json 事件)只出现在 `infrastructure/claude_runner.py`(ADR-003 防腐纪律)
- 端口契约不变:`run()` 签名、`ClaudeResult`、失败分级(timeout/fatal/execution + 带会话降级)全部沿用
- `WXROT_CC_PERSISTENT=0` 时池完全旁路,走现状 one-shot 原路径
- 单写者:同 cc_session_id 至多一个活进程;指纹不同宁可打断不分叉
- 测试用 fake 进程注入,不起真 CLI;PIPESTATUS 验真退出码

---

### Task 1: Settings 三配置

**Files:**
- Modify: `apps/server/src/config.py`
- Test: `apps/server/tests/unit/test_settings_persistent.py`(新建)

**Interfaces:**
- Produces: `Settings.cc_persistent: bool = True`、`Settings.cc_idle_ttl_sec: int = 1800`、`Settings.cc_pool_max: int = 6`

- [ ] 失败测试:默认值 + env 覆盖(`WXROT_CC_PERSISTENT=0` → False)
- [ ] 实现:config.py 加三字段(带注释:ADR-004 D4/D8)
- [ ] 跑绿 → commit

### Task 2: _PooledSession——包装、FIFO 配对、reader、崩溃唤醒

**Files:**
- Modify: `apps/server/src/infrastructure/claude_runner.py`(新增类)
- Test: `apps/server/tests/unit/test_persistent_pool.py`(新建)

**Interfaces(Produces,后续任务依赖):**
```python
class _PendingTurn:
    future: asyncio.Future      # resolve 为 result 事件 dict
    recorder: object | None
    prompt: str

class _PooledSession:
    sid: str
    fingerprint: tuple
    def __init__(self, sid, fingerprint, proc, *, err_buf_factory=...): ...
    @property
    def busy(self) -> bool                 # current 或 pending 非空
    @property
    def idle(self) -> bool
    def touch(self) -> None                # last_active = monotonic
    async def submit(self, prompt, recorder) -> asyncio.Future
        # 锁内:closed → ClaudeExecutionError;current 闲则占位/忙则入队;
        # stdin 写 user JSON 行;BrokenPipe → close 并抛
    async def start(self) -> None          # 起 reader/err_task
    async def close(self, *, grace: float = 15.0) -> None
        # 幂等;SIGTERM→wait(grace)→kill;未完成 future 全部
        # set_exception(ClaudeExecutionError);出池标志 closed=True
```

行为规格(fake proc 注入:预填 stdout 的 `asyncio.StreamReader` + 可写 stdin writer):
- reader 循环:逐行 `_consume(line, current.recorder)`;result 行 → 队首 future.set_result(ev);EOF → close(fail 全队列)
- **FIFO 顺序**:submit A、submit B 后 stdout 先 result(A) 再 result(B) → A.future 先就绪且各得各的;A 的 assistant 事件落 A.recorder、B 的落 B.recorder(轮边界 = result)
- 崩溃(EOF 且无 result):所有未完成 future 抛 `ClaudeExecutionError`(带 stderr 尾部)
- close 幂等:二次调用无副作用

- [ ] 失败测试 ×3(FIFO 配对+recorder 路由 / EOF 崩溃唤醒 / close 幂等)
- [ ] 实现 `_PooledSession` + `_PendingTurn`
- [ ] 跑绿 → commit

### Task 3: runner 池集成——分流、指纹、降级、abort

**Files:**
- Modify: `apps/server/src/infrastructure/claude_runner.py`
- Test: `apps/server/tests/unit/test_persistent_pool.py`(追加)

**Interfaces:**
- Consumes: Task 2 的 `_PooledSession`
- Produces:
```python
# runner 内部
def _fingerprint(cwd, model_argv, permission_mode, pack_dirs) -> tuple
async def _pooled_exec(self, prompt, session_id, *, cwd, model_argv,
                       permission_mode, pack_dirs, env, recorder) -> ClaudeResult
async def close_pool(self) -> None          # main lifespan 用
# _spawn(args, cwd, env) 可 patch 的工厂方法(测试注入 fake 进程)
```

行为规格(monkeypatch `_spawn`):
- 池命中(同指纹):复用进程,第二次 run() 不再 spawn;stdin 出现两行 user JSON
- 指纹不同+空闲:旧进程被 close,新进程按新指纹起(`--model` 变化场景)
- 指纹不同+忙:**直接 close 打断**(实现决策,偏离 ADR 字面"等 result":谁切换谁打断,被打断轮走 run() 既有"带会话失败→one-shot 降级"自愈;避免 idle 等待循环与 C 竞态;代码最简)
- 池路径进程崩溃(首喂即 EOF):run() 抛 → 顶层 except 分级 → 降级 one-shot(None)重跑一次——现有重试结构天然覆盖,断言降级调用发生
- 首见会话(session_id=None):走 one-shot,argv 无 `--input-format`
- `cc_persistent=False`:同 sid 两次 run() 都走 one-shot,池空
- `abort_active()`:one-shot 活进程 + 全池 close
- argv 组装抽公共:池进程 `claude -p --input-format stream-json --output-format stream-json --verbose --resume <sid> [..]`,env/stderr/16MB limit 与现状同参

- [ ] 失败测试 ×6(命中复用/指纹空闲换/指纹忙打断+降级/None 不进池/开关旁路/abort)
- [ ] 实现 `_fingerprint` / `_pooled_exec` / `_spawn` / `run()` 分流 / `abort_active` 扩展
- [ ] 跑绿 → commit

### Task 4: TTL sweeper + 池上限

**Files:**
- Modify: `apps/server/src/infrastructure/claude_runner.py`
- Test: `apps/server/tests/unit/test_persistent_pool.py`(追加)

**Interfaces:**
- Produces: `runner.start_sweeper()`(main 启动时调;池空则惰性无循环负担)、`_sweep_once()`(测试直调)
- sweeper 周期 60s:`idle and now-last_active > cc_idle_ttl_sec` → close;池大小 > `cc_pool_max` → 按 last_active 最旧回收空闲者

- [ ] 失败测试 ×2(TTL 到点回收空闲、池超限 LRU 回收;忙进程绝不被回收)
- [ ] 实现 → 跑绿 → commit

### Task 5: main.py 优雅停机接线

**Files:**
- Modify: `apps/server/src/main.py`(lifespan)
- Test: 现有 test_main.py 或最小注入断言(若已有 lifespan 测试则回归)

**行为:** lifespan startup `runner.start_sweeper()`;finally `await claude.close_pool()`(在 task.cancel 之后、schedule.shutdown 之前);`cc_persistent=False` 时二者 no-op。

- [ ] 实现接线(带注释:与 graceful-shutdown 120s 的配合)
- [ ] 回归 → commit

### Task 6: 全量回归 + 真 CLI e2e

- [ ] `pytest` 全绿(现有 365+ 新增;PIPESTATUS 验真)
- [ ] 真 CLI e2e 脚本(tmp 目录):同会话两条消息→池命中、上下文保持;第三条换模型→指纹重起;`_sweep_once()` 模拟 TTL→回收;再发消息→resume 无损(对齐 ADR §1.2 T0~T4)
- [ ] build + 带缓冲重启(sleep 10 后台;重启杀本会话)
- [ ] push

## Self-Review

- 覆盖 ADR-004 §3:D1(Task 3 分流+降级)、D2(Task 2)、D3(Task 3)、D4(Task 1/4/5)、D5(Task 2/3 崩溃路径)、D6(Task 3 超时经 wait_for+close)、D7(Task 3 abort)、D8(Task 1/3 开关)、D9(无代码,语义自然成立)✓
- D6 超时:run() 池路径 `await asyncio.wait_for(turn.future, timeout=deadline-now)`;到点 → `session.close()`(打断当前轮)→ 抛 `ClaudeTimeoutError`——写在 Task 3 行为规格,实现时落在 `_pooled_exec` ✓
- 占位符:无 TBD/TODO;接口签名已定 ✓
