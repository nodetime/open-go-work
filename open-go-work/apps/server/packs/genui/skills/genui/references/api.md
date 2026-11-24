# GenUI 桥契约(window.ogw)

宿主(平台 Web/移动端预览面板)在沙箱 iframe 内注入。**页面不得假设桥一定存在**(直开文件时无桥),一律判空降级。

## 接口

### open-go-work.sendFollowUpMessage({ prompt, title? }) → Promise<void>
把用户在 UI 里的明确动作(点"继续""提交参数"类按钮)作为下一条消息发给当前 CC 会话。
- 只在用户显式动作时调用;**禁止**在滑块 oninput 等高频事件里自动触发
- prompt 写"用户视角的完整意图+当前关键参数",如 `把振幅调到 5 后的曲线保存为默认状态`(参数=8,频率=2)
- title 用于消息卡片的展示名,缺省用"UI 追问"

### open-go-work.getWidgetState() → Promise<{ modelContent, privateContent } | null>
读上次保存的状态快照。恢复页面控件初始值用。

### open-go-work.setWidgetState({ modelContent, privateContent }) → Promise<void>
保存状态。**modelContent 进下一轮模型上下文——保持最小**(只放模型必须知道的参数/结论,
建议 ≤1KB);privateContent 是页面私有数据(不限,本地持久化)。

### open-go-work.onGlobals(cb) / open-go-work.offGlobals(cb)
订阅宿主主题变更(当前主要为暗/亮切换),cb 收到 `{ theme: "dark" | "light" }`。

## 状态与唤醒分离

调控件只改内存/setWidgetState,**不唤醒 agent**;只有 sendFollowUpMessage 才产生新消息。
这是刻意设计:交互抖动不应烧 token(对齐 ZCode Gen UI 的显式唤醒决策)。

## 页面红线

- 零外部网络依赖(无 CDN/字体/图片外链)——沙箱可能完全离线
- 不尝试 fetch/XMLHttpRequest 顶层页面资源;不做弹窗
- 单文件 ≤512KB;大数据用 privateContent 或提示用户走文件交付
