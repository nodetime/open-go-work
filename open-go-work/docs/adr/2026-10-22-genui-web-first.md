# ADR-011 · GenUI 能力:Web/移动优先,技能包即开关

日期:2026-10-22 · 状态:已接受(用户拍板:开工,能力做成用户可选开关)

## 背景

用户要求平台具备 GenUI(CC 实时生成 UI、渲染、交互),仅面向 **Web 端/移动端**(微信端不做)。约束:CC 是黑盒,控制不了底层代码。

调研结论(2026-10-22):
- **协议层**:AG-UI 1.0(agent↔前端交互事件)、A2UI v0.9(Google,UI 意图声明,组件目录按租户配)——行业分层「Agent Spec 跑什么 / AG-UI 载交互 / A2UI 定义用户摸什么」
- **ZCode**(zai-org/ZCode,Codex CLI fork):GenUI 两层架构已开源——轻量 Gen UI(按需生成 HTML+宿主三函数桥:`widgetState`/`setWidgetState`/`sendFollowUpMessage`)+ UI Plugin(MCP Apps 协议,Excalidraw 画板示例:元素级 apply_operations+选区回流)。**其交互面板目前仅 Desktop,Web/移动未支持**——是我们的差异化窗口
- ZCode 证明了全部关键件(桥/契约/画板协议/沙箱)可不动 agent 内核在壳层实现

## 决策

1. **能力即技能包,挂载即开关**:GenUI 做成内置技能包 `genui`,项目挂载=启用,卸载=关闭。复用现有 skill_pack/project_pack 体系,**零新表零迁移**
2. **开关的第一性理由是上下文卫生**:技能包注入=提示词上下文占用,对不使用 GenUI 的常规任务是负干扰。默认不挂,用户显式开启;SKILL.md 本体精简,契约细节放 references/ 按需加载
3. **壳层实现三件套**(不动 CC):
   - 生成契约:genui 技能包约束 CC 产出单文件 HTML(内嵌 JS、无外部依赖、约定桥调用)
   - 渲染:Web/移动聊天页识别 Write `*.html` → 渲染「生成 UI」卡片 → 点击展开沙箱 iframe(前端 fetch 文件内容→srcdoc 包装,注入 `window.open-go-work` 桥脚本)
   - 交互回流:桥的 `sendFollowUpMessage(prompt)` → 平台发消息 API → 注入当前 CC 会话(消息管线复用);`widgetState` 双通道(modelContent/privateContent)本地持久化
4. **沙箱红线**:iframe `sandbox`(无 allow-same-origin 初始版)、无文件访问、无 Node——对齐 ZCode Gen UI 权限边界
5. **里程碑**:M1=开关+技能包+预览+追问回流(本 ADR 落地范围);M2=Excalidraw 画板 MCP server(元素级操作协议照抄 ZCode);M3=协议化(A2UI parts 流+租户组件目录)

## 不做/边界

- 微信端任何 GenUI 渲染(IM 协议限制)
- Tweak 宿主控件、A2UI 渲染器接入(M3 评估)
- 多人实时协作画板(ZCode 也没做)

## 动作清单

1. [x] ADR-011 本体
2. [x] `packs/genui/`(SKILL.md 精简 + references/api.md 契约)
3. [x] 注册目录 + 项目1 挂载验证
4. [x] 前端:chat 页 HTML 卡片 + 沙箱预览 + open-go-work 桥(srcdoc 注入)+ 追问回流
5. [x] 测试回归 + 发版

## 复活/回滚

技能包卸载即完全关闭(无 DB/迁移残留);前端面板在项目未挂 genui 包时不激活。
