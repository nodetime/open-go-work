# 教训:通栏薄命中区 + pointer capture = 移动端手势黑洞

**日期**:2026-12-11
**提交**:3a4acde(修复)、5188cbb/3d7ba97(同期虚拟化,与本 bug 无关)
**一句话**:用户报「上滑不加载历史消息」,病灶却在 40px 外的输入条拖把手——**任何横跨全宽的薄命中区控件,配上 pointer capture,在手机上都是拇指手势的黑洞**。

---

## 1. 现象与时间线

- 用户(手机)反馈:消息流向上滑,**很多时候**不触发「加载更早」
- 「很多时候」是关键线索:起滑点落在某区域才中招,起点在消息区上半部则正常
- 同期刚上线消息流虚拟化(5188cbb),第一时间怀疑新改动——**排查后确认与本 bug 无关**(桌面视口程序滚动可正常触发翻页)

## 2. 根因链(完整因果,一环不能少)

```
输入卡上缘有通栏拖高手柄(absolute -top-1.5, left-0 right-0,高 12px,
  横跨全宽——为鼠标拖拽设计,cursor-row-resize)
      ↓
首屏内容少的会话,手柄恰落在屏幕下半部 = 拇指上滑的天然起点区
      ↓
触摸 pointerdown 命中手柄 → setPointerCapture 锁定
      ↓ 整个上滑手势被劫持为「拖高输入框」
onPointerMove: baseH = min(innerHeight*0.6, h + Δy) → 实测 500px
      ↓
输入框 40→500px → flex-1 的消息区被挤到 74px
      ↓
消息流从未滚动 → scroll 事件不产生触顶 → 「加载更早」永不触发
      ↓ 且 baseH 写入 localStorage——中招一次,输入条一直高
```

用户感知的「上滑」自始至终没有滚过消息区——他其实一直在拖输入条。

## 3. 为什么这个坑有代表性

### 3.1 症状与病灶异地

报障是「消息不加载」,直觉会把排查引向触顶加载逻辑(scrollTop 阈值、游标、翻页 API)。实际病灶在**另一个组件**(输入条手柄),通过**布局挤压**间接杀死滚动。这类「A 报障、B 生病」的 bug,只盯着 A 的代码看永远找不到。

### 3.2 桌面直觉在移动端反转

12px 通栏命中区对鼠标是**精确目标**(有 cursor 提示、hover 预览);对触摸是**地雷**(无 hover、命中即锁定、落点还在拇指热区)。同一控件,输入设备的改变让「好用」直接变「有害」。

### 3.3 pointer capture 放大伤害

`setPointerCapture` 把后续所有 move 事件都归到手柄——用户即使用手指划回消息区也逃不掉。capture 对鼠标是正确工具(拖出控件仍有效),对触摸是单行道。

### 3.4 持久化让误操作定格

误拖出的高度进了 localStorage,重启也在。**用户误操作可触发的持久化,必须有显式复位途径**(本例:双击手柄复位,幸而保留了)。

## 4. 定位方法(可复用的部分)

1. **手机视口 + 真触屏复现**:playwright `is_mobile/has_touch` + CDP `Input.dispatchTouchEvent` 合成 flick。注意:原始 touch 序列≠滚动手势,`synthesizeScrollGesture` 在 headless 也未必生效——**滚动链路验证可用程序赋值 scrollTop 替代**(scroll 事件照常触发)
2. **量布局盒,别只看事件逻辑**:`elementFromPoint(x, y)` 找触摸落点 + `getBoundingClientRect` 量盒子——决定性证据是「消息区 clientH 534→74、textarea 40→500」这组数字,一行日志都 没有
3. **数值对账**:合成手势 620→160px,`h + Δy = 40+460 = 500`,与实测 taH 500 逐位吻合——根因锁死的最后一环
4. **先红后绿**:修复前先写失败测试(vitest DOM 派发 `pointerType:"touch"` 的 pointerdown),bug 自动化表达后再修

## 5. 通用规约(写新 UI 时过一遍)

- [ ] **直接操控类指针(touch/pen)不得命中精细拖拽控件**——pointerdown 处 `if (e.pointerType !== "mouse") return`,或命中区收窄到可视手柄本体(不 通栏)
- [ ] 通栏薄命中区(分隔条/边缘 resize 条/下拉把手)上移动端前必查:它落在拇指热区吗?
- [ ] pointer capture 只用于鼠标语义的拖拽;触摸拖拽若确需,必须有明显的视觉手柄 + 足够命中面积
- [ ] 用户可持久化的 UI 偏好,给显式复位入口(双击/长按/设置项)
- [ ] 排查「滚动/加载不触发」类 bug,第一步量布局盒(scrollHeight/clientHeight/相关元素 rect),第二步才看事件逻辑——**视口被挤没的滚动容器,事件逻辑永远是好的**

## 6. 关联

- 修复:`apps/web/src/pages/chat/shared.tsx` `InputResizeBar` 指针类型门
- 测试:`apps/web/tests/dom/inputResize.test.tsx`(触摸/触笔不劫持 + 鼠标回归保护)
- 复现脚本(一次性,留档):`apps/server/data/work/p1/tmp/ogw-verify/mobile_scroll_*.py`
- 同日上线无关改动:消息流虚拟化(docs 见提交 5188cbb)
