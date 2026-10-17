# ADR-011 · 架构三层锁(AST / mypy / 契约套件)

日期:2026-10-17 · 状态:已接受(当日落地,592 测试全绿)

## 背景

DDD 红线「domain 是业务唯一标准解释源」此前只有一层执法:AST 契约测试
锁 import 方向。两层缺口:①注入对象的**形状**无检查(传错对象运行时才炸);
②端口的**行为**无判据(「整层可替换」是口号不是证明)。鸭子类型注入
(approval_service.redact / pw_service.mgr)靠人肉注释维持,属隐形契约。

## 决策

三层锁,各锁一件事:

| 层 | 锁什么 | 机制 | 成本 |
|---|---|---|---|
| L1 import 方向 | 谁都不许越界 | AST 契约测试(已有) | 零 |
| L2 参数形状 | 注入的必须是鸭子 | `typing.Protocol`(Redactor/PwRuntime 新增两处)+ mypy(mypy.ini 五文件面)+ pytest 门禁(正例绿+负例必拦) | mypy 已在 venv |
| L3 行为契约 | 换实现必须同样能跑 | Replier 契约套件(parametrize 注册表,新渠道加一行) | 4 用例 |

要点:
1. **Protocol 用结构化匹配**:infrastructure 零 import 零继承即满足;
   回调协议参数标仅位置(`/`)以兼容普通函数。
2. **mypy 门禁带自证**:`test_门禁有效_错形状注入必须被拦` 用负例证明
   锁会锁,防止门禁空转。
3. **BaseModel 不进此题**:pydantic 校验数据边界(schemas/config 已用),
   行为契约归 Protocol。原则:过边界的数据用 BaseModel,过边界的能力用 Protocol。
4. **组装根特权**:main.py 直连具体类取实现特有成员(cc_dispatch),
   不许隔着端口摸实现细节(mypy 会正确拦截)。

## 后果

- 首跑即抓到一个真实类型穿透(main.py 隔端口摸 last_dispatch),已修
- mypy 面暂为五个关键文件(main/ports/两服务/pw_manager),扩面走小步
- ADR-010「整层可替换」的判据从此有落点:契约套件绿灯
