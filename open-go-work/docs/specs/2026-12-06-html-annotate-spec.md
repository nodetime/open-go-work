# HTML 预览三件套:抓取/注释/绘制 —— 施工规格(P1.5,2026-12-06)

> 上游:P0 选中引用闭环(ef893c4)。本篇=Orca「Annotate 箭头菜单」三件套的移植:
> 抓取(Grab page element)/注释(annotation tray)/绘制(Draw on screenshot)。
> 用户实拍参考:uploads/2026120600045{1,2}*.png(浮动工具条+红框圈选)。
> 决策:后端继续零改动(纯文本序列化);元素截图不引 html2canvas(重库,红框绘制承担视觉指示)。

## 1. 引用模型扩展(quote.ts)

FileQuote 加 `variant` 判别字段(旧消息无 variant 按 from 值回退):

| variant | 语义 | 载荷字段 | chip 显示 |
|---|---|---|---|
| `lines`(缺省) | 源码行段(P0) | from/to | 📄 name:60-62 |
| `text` | 预览选中段(P0 md 降级) | text | 📄 name·选中段 |
| `element` | 网页元素抓取 | html+style 摘要 | 🧲 name·元素 |
| `note` | 元素注释 | anchor+note | 📝 name·注释 |
| `draw` | 圈选绘制 | shapes+说明 | ✏️ name·圈选 |

序列化格式(与 P0 同族,CC 可读):

```
(引用 index.html 网页元素 <button class="btn">,请按片段与样式修改)
> <button class="btn">确定</button>
> 样式: color:#333;font-size:14px;padding:8px 16px
(注释 index.html 共 2 条)
> ① <button class="btn">: 按钮颜色太浅,对比度不够
> ② <h1>: 标题换行奇怪
(圈选 index.html 页面区域 1 处)
> 区域(左 320,上 88,宽 210,高 46): 这个按钮和文字重叠了
```

## 2. 三模式状态机(HtmlAnnotate 组件)

预览头部浮动工具条(深色,仿 Orca):`抓取 | 注释 | 绘制 | ✕退出`;激活态高亮。

- **browse**(默认):普通预览,无拦截
- **grab**:iframe 注入 inspect 桥 → hover 高亮(outline)+信息条(tag+文本摘要+尺寸)→
  click 元素 → 抓 outerHTML(≤1500 字符)+computed 摘要(色/字/距 8 项内)→
  `ogw:quote-add` variant=element
- **note**:同 grab 的选中,但 click 后父层弹行内输入框 → 回车入托盘(variant=note);
  编号标记 ①② 钉在 overlay(锚=元素中心点),点击标记可看/删
- **draw**:父层 SVG overlay 接管指针 → 矩形/箭头/自由笔(红 #E5484D,仿用户图2)→
  松手弹一句话输入(可空)→ shape 冻结+入托盘(variant=draw);shapes 序列化为坐标文本

托盘=useChat 的 quotes 数组(天然攒批,随消息发);「清空本页标注」按钮一次清 draw/note。

## 3. 沙箱桥(安全边界不变)

- iframe 仍 `sandbox="allow-scripts allow-popups"`(无 same-origin,拿不到父 cookie)
- 注入方式:srcDoc 前拼 `<script>`(inspect 桥:mouseover/click → postMessage
  {type:'ogw-inspect',tag,cls,text,rect,html,style});桥脚本只读 DOM,零写
- 父监听 message 按 `ev.source === iframe.contentWindow` 过滤,坐标经 iframe
  offsetRect 换算到父层(绘制 overlay、编号标记定位用)
- grab/note 模式向 iframe postMessage 开关拾取(重进模式重注入状态)

## 4. 落点文件

| 文件 | 改动 |
|---|---|
| `lib/quote.ts` | variant 联合+序列化/反解扩展(旧格式向后兼容,往返测试补) |
| `components/HtmlAnnotate.tsx` | 新:三模式容器+工具条+SVG overlay+编号标记+桥监听 |
| `pages/files/shared.tsx` | FilePreviewBody html 分支换 HtmlAnnotate 包 iframe |
| `pages/chat/shared.tsx` | QuoteChip 按 variant 图标/短显 |
| tests/quote.test.ts | 新 variant 序列化往返+旧格式回归 |

## 5. 边界

- 非 html 文件不受影响;html 源码态(viewMode=source)不启用三件套
- 抓取超大元素:html 截断 1500 字符+标注;样式摘要白名单(color/background/font/
  padding/margin/border/border-radius/display)
- iframe 内脚本错误不外溢(桥 try/catch 静默)
- 移动端:工具条触控目标≥40px;绘制单指
