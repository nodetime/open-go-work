---
name: genui
description: 生成可交互 UI(GenUI)——用户要"做个界面/可视化/交互演示/小工具页面"且平台为 Web/移动会话时使用;产出单文件 HTML 由宿主沙箱渲染,支持追问回流
---

# GenUI:生成可交互 UI

**何时用**:用户明确要交互界面/可视化/演示器/计算器/原型页(如"做个滑块演示""生成一个可交互图表"),
且当前是平台 Web/移动会话。纯文档/报告类请求**不要用**(那会白白撑大上下文)。

**怎么做**:写一个**单文件 HTML** 到项目 `genui/` 目录(不存在则创建),文件名用英文短横线:

- 一切自包含:`<style>`/`<script>` 全内嵌,零外部 CDN/字体/图片外链
- 移动优先自适应,暗色主题(`#0a0a0a` 底、`#fafafa` 字),无框架,原生 JS
- 状态要变的内容(滑块/开关/输入)用受控控件驱动渲染
- 如需"带着当前参数继续问",在页面加一个按钮,点击时调用宿主桥:

```js
// 宿主已注入,直接判空调用;离开沙箱环境静默降级
if (window.wxrot?.sendFollowUpMessage) {
  window.wxrot.sendFollowUpMessage({ prompt: `当前参数:振幅=${amp}`, title: "继续调整" })
}
```

- 需要恢复状态时读 `window.wxrot?.getWidgetState()`;保存用 `window.wxrot?.setWidgetState({ modelContent, privateContent })`
  (modelContent 会进入下一轮对话上下文,保持精简)

**桥 API 完整契约与设计规范**:见 `references/api.md`(用到桥时再读,平时不用加载)。

**生成后**:回复正文里用一句话说明文件路径与可交互点,不要把整段 HTML 贴进对话。
