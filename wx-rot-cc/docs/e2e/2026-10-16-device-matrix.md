# e2e 自测报告:移动端机型矩阵巡检(9 机型 × 8 视图)

- **测试对象**:build `8a9e738`(desktop/mobile 双版本迁移 + 工具条一行锁定之后)
- **工具**:Playwright 机型矩阵脚本(已入库 `apps/web/scripts/device_matrix.py`,可复用回归)
- **时间**:2026-10-16

## 机型矩阵

| 档位 | 机型 | 视口 | 意图 |
|---|---|---|---|
| 最小屏 | iPhone SE 3 | 375×667 | 老款底线 |
| 主力 | iPhone 16 / 16 Pro | 393×852 / 402×874 | 最大保有量 |
| 大屏 | 16 Pro Max / 17 Pro Max | 440×956 | 最宽档 |
| 新代 | iPhone 17 | 402×874 | 最新款 |
| 安卓旗舰 | Pixel 8 | 412×915 | 安卓默认 |
| 危险窄屏 | Android 360(小米/华为主流) | 360×780 | 比设计基线窄 15px,溢出重灾区 |
| 基准 | iPhone 13 | 390×844 | 设计基线 |

## 断言与结果

每机型 × 8 视图(chat/settings/projects/models/overview/messages/schedules/packs),四项断言:

1. JS 零异常(pageerror)
2. **零横向溢出**(scrollWidth ≤ innerWidth+1)
3. chat 视图发送钮右缘不出视口
4. fail 即截图留档

**结果:72/72 全绿 ✅**——含 360 窄屏(chat 发送钮右缘 383 ≤ 视口)与 SE 老款。
截图抽查:[Android 360 chat](https://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261016/matrix-android360-chat) · [17 Pro Max chat](https://nodetimetop.oss-cn-hongkong.aliyuncs.com/share/20261016/matrix-17promax-chat)

## 使用(以后大改版回归)

```bash
export WXROT_ADMIN_KEY=<key>
PYTHONPATH=~/.local/lib/python3.12/site-packages \
  python3 apps/web/scripts/device_matrix.py
```

## 结论

- 通过:全矩阵零溢出零异常;此前用户实报的「发送钮下坠」类问题已由 flex-nowrap 锁定 + 弹性件收缩根治
- 局限(如实):仿真视口 ≠ 真机(微信内置浏览器 UA/输入法行为/橡皮筋滚动仍需真机抽查);矩阵未含折叠屏与平板
