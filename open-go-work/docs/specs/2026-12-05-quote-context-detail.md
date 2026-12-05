# 选中引用与上下文定位 —— P0 详细设计文档

> 版本 v1.1 · 2026-12-05 · 上游总纲:`2026-12-05-quote-context-design.md`(原则/架构/分期/决策点)
> **决策状态:D1-A / D2-A / D3-A 全部采纳(2026-12-05 用户拍板);施工走父子 Agent 编排**
> 前提:决策点 D1-A(文本序列化)、D2-A(assistant+引用 chip)、D3-A(不含 HTML 沙箱)按推荐项施工;拍板不同则 §2/§6 相应调整

---

## 1. 数据结构与序列化(新文件 `apps/web/src/lib/quote.ts`)

```ts
/** 文件引用(原则一:圈划不转述;原则二:锚是行号语义坐标)。 */
export interface FileQuote {
  path: string   // 相对项目根,如 "src/api/routes.py"
  from: number   // 起始行 1-based(含)
  to: number     // 结束行(含);md 预览选中无行号时 from=to=0
  text: string   // 选中原文字符,发送前截断 2000 字符(保真上限)
}

/** 发送序列化:引用块追加在用户文本之后(与附件注入同族,后端零改动)。
 *  格式(CC 与微信两端都可读):
 *    (引用 src/api/routes.py 第 860-875 行,请用 Read 工具查看原文)
 *    > 选中第一行
 *    > 选中第二行
 */
export function serializeQuotes(text: string, quotes: FileQuote[]): string

/** 回显反解:从历史/回显 prompt 中剥出引用块(与 stripAttachInjection 同分工)。 */
export function extractQuotes(prompt: string): { clean: string; quotes: FileQuote[] }

/** md 预览选中(无行号)的降级格式。 */
export function mdQuote(path: string, selText: string): FileQuote

/** chip 短显:"routes.py:860-875"(原则五:文件名优先,全路径 title 里)。 */
export function quoteLabel(q: FileQuote): string
```

**序列化格式精确规范**(反解正则的锚,两函数必须对称):

```
(引用 {path} 第 {from}-{to} 行,请用 Read 工具查看原文)
(> 每行一条,前缀 "> ")
```
- 无行号(md 选中):`(引用 {path} 预览选中,请用 Read 工具查看原文)`
- 反解正则:`/\(引用 ([^)]+?) (?:第 (\d+)-(\d+) 行|预览选中),请用 Read 工具查看原文\)\n((?:> .*(?:\n|$))*)/g`
- **多引用**:按选中时间序追加,块间空行分隔
- **嵌套防护**:用户文本里手打 `(引用 …)` 的概率极低,但 extractQuotes 只认「块后紧跟 > 行」的完整形态,误伤面收窄到零(单独一行括号注记不匹配)

## 2. 源码态行号化渲染(`pages/files/shared.tsx`)

### 2.1 新组件 CodeLines(替换 source 态的 `<pre>`)

```tsx
/** 行号化源码渲染(P0-1):每行 data-line=行号,行号列 select-none。
 *  选中计算与跳转高亮都以 data-line 为锚(原则二)。 */
function CodeLines({ content, highlight }: { content: string; highlight?: number }) {
  const lines = content.split("\n")
  return (
    <div className="min-h-0 flex-1 overflow-auto font-mono text-[11px] leading-relaxed">
      {lines.map((l, i) => (
        <div key={i} data-line={i + 1}
             className={cn("flex px-1", highlight === i + 1 && "bg-primary/10")}>
          <span className="w-9 shrink-0 select-none pr-2 text-right text-muted-foreground/50">
            {i + 1}
          </span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">{l || " "}</span>
        </div>
      ))}
    </div>
  )
}
```

要点:
- **行号列 `select-none`**:鼠标拖选不会把行号混进引用文本
- 性能:P0 直渲染。64KB 截断上限 ≈ 数千行,现代浏览器可扛;实测卡顿再上分块渲染(§7 兜底)
- `highlight` 由事件桥跳转传入,进入视口时加 `animate-flash`(1.5s 背景渐隐)

### 2.2 FilePreviewBody 接线

source 态(含非 html/md 的默认态)从 `<pre>` 换 `<CodeLines>`;diff 态不动(DiffView 已按行渲染)。

### 2.3 选中行计算(引用坐标来源)

```ts
/** 从当前 Selection 算行段:锚点/焦点节点各自向上找最近的 [data-line],
 *  取 min/max;找不到(选在行号列外)返回 null。 */
function selectionLines(root: HTMLElement): { from: number; to: number } | null
```
实现:`selection.anchorNode` → `closest('[data-line]')`,focusNode 同理;`from = Math.min(a, f)`,text 直接用 `selection.toString()`(行号列已 select-none,天然干净)。

## 3. 选中浮层 QuotePopover(新文件 `components/QuotePopover.tsx`)

```
┌────────────────────────────┐
│  860  @router.get("/api/projects/{project_id}/file"…   │ ← 选中 860-875
│  861  async def file_read(request: Request…            │
│         …                                              │
│                  ┌──────────────┐                      │
│                  │ 📄 引用到输入框 │   ← 浮层,选区上方居中 │
│                  └──────────────┘                      │
```

行为规格:
- 触发:预览容器 `onMouseUp`(桌面)/`selectionchange` 稳定 300ms(移动端,长按选词)
- 定位:`selection.getRangeAt(0).getBoundingClientRect()`,浮层贴选区上缘居中;贴顶时翻到下缘
- 内容:单按钮「📄 引用到输入框」;按钮下方小字预览 `quoteLabel`(路径:行段)
- 点击:`window.dispatchEvent(new CustomEvent("ogw:quote-add", { detail: FileQuote }))` → 清空选区 → 浮层带 `animate-pop` 消失
- 消失条件:选区清空 / 点击别处 / Esc / 滚动(选区脱离视口)
- **不出现的场景**:编辑态(textarea 原生选择不接管)、diff 态(只读视图,P1 议)、选区 <1 字符

**md 态降级**(P0):渲染 DOM 无 data-line,`selectionLines` 返回 null → 走 `mdQuote(path, selText)`,引用带 path 不带行号,浮层预览标注「预览选中(无行号)」。

## 4. 引用 chips 与输入链

### 4.1 useChat 新状态(`hooks/useChat.ts`)

```ts
const [quotes, setQuotes] = useState<FileQuote[]>([])
// 挂载期监听 ogw:quote-add → setQuotes(qs => [...qs, detail])(原则四:攒批)
```

### 4.2 send() 改动(useChat.ts:928,最小侵入)

```ts
async function send(textArg?: string) {
  const raw = (textArg ?? input).trim()
  const qs = textArg == null ? quotes : []   // 跟随按钮发送(followUp)不带引用
  const text = serializeQuotes(raw, qs)
  ...
  setQuotes([])                               // 与 setPending([]) 同位置清空
  ...
  catch { setQuotes(qs) }                     // 失败还原,与 pending 还原同族
}
```
乐观 user 气泡的 `text` 存**序列化后全文**(回显反解靠 extractQuotes,与附件注入同构——`shared.tsx:446` 修改人类消息的原文回填也要经 stripAttachInjection+extractQuotes 还原)。

### 4.3 QuoteChips 组件(`pages/chat/shared.tsx`,PendingChips 紧邻同族)

```
┌──────────────────────────────────────────────┐
│ 📄 routes.py:860-875 ×  📄 notes.md(预览) × │  ← 引用 chips 行
│ 📎 report.pdf ×                              │  ← 既有附件 chips(PendingChips)
│ ┌──────────────────────────────────────────┐ │
│ │ 给云端智能体派个活…                       │ │
│ └──────────────────────────────────────────┘ │
```
- chip 点击 = **回跳**(原则五):dispatch `ogw:open-file {path, line: from}`;× 移除
- 挂载点:Desktop.tsx:231 / Mobile.tsx 输入卡,PendingChips 正上方

### 4.4 user 气泡回显(TurnView user 分支)

`extractQuotes(text)` → 正文渲染 `clean`,chips 渲染 `quotes`(点击同回跳)。与 `stripAttachInjection` 叠加执行,顺序:先 strip 附件注入段,再 extract 引用块。

## 5. file:line 链接化与事件桥

### 5.1 Md.tsx 预处理 + 自定义链接

```tsx
/** file:line 模式 → markdown 链接(预处理,流式重跑无妨,纯正则)。
 *  模式:`路径.扩展名:行号`,路径段 [A-Za-z0-9_./-],扩展名 1-4 字母。
 *  跳过 fenced code 块内部(代码块里的路径是数据不是导航,原则五不越界)。 */
const FILE_LINE_RE = /([A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z]{1,4}):(\d{1,5})/g
// 替换为 [path:line](#ogw-open:path:line)

// Streamdown components 自定义 a:
a: ({ href, children }) => href?.startsWith("#ogw-open:")
  ? <button onClick={() => openFileLine(decodeURIComponent(href.slice(9)))}>{children}</button>
  : <a href={href}>{children}</a>
```

**fenced code 跳过实现**:预处理时按 ``` 分段,只对非代码段做替换。

### 5.2 事件桥 `ogw:open-file`(与 ogw:new-session 同族)

```ts
// 负载
{ path: string; line?: number; projectId?: number }
```

| 环节 | 实现 |
|------|------|
| 发射方 | Md 链接点击(§5.1)、QuoteChip 点击(§4.3) |
| 监听方 | Desktop.tsx / Mobile.tsx 挂载期 `addEventListener("ogw:open-file")` |
| 联动 | `setFilesOpen(true)` + 把 `{path,line}` 传入 useFilePanel 新方法 `openAt(path, line)` |
| openAt | `source.file(path)` 拉内容 → setPreview → source 态 → useEffect 后 `querySelector([data-line="${line}"])` scrollIntoView({block:"center"}) + highlight |
| 项目归属 | projectId 缺省 = 当前会话项目;引用来源记录的是当前项目文件(预览只在项目内,天然成立) |

## 6. 滚动位置记忆(P0-5,原则二的降级面:像素态只做缓存)

- 存储:`sessionStorage`,key = `ogw_scroll:{projectId}:{path}`(全屏层与侧栏共用——同一文件同一位置)
- 写入:预览滚动容器 onScroll 防抖 500ms
- 恢复:preview 设置后 rAF 一帧再 `scrollTop = 存值`(等渲染完)
- 清理:session 结束自动清(sessionStorage 语义);文件内容变了位置可能漂移——可接受(Orca 同款取舍:session-only)

## 7. 边界情况清单

| 场景 | 行为 |
|------|------|
| 文件 64KB 截断(`truncated:true`) | 仍可引用;行号只到截断处,引用块自含 text 片段,CC 拿 Read 能看全(原则一保真) |
| 选区跨编辑态 | 编辑态不出现浮层(§3) |
| 引用后文件被删/改名 | chip 回跳 404 → FilePanel 显示「文件不存在」既有错误路径,不炸 |
| text > 2000 字符 | 截断+尾部加 `…(截断)`,Read 指令兜底 |
| 微信端 | 收到序列化文本;格式已按微信排版(引用块紧凑、路径短显);实弹验证入验收 |
| 同文件同段重复引用 | 允许(chips 去重可后加,不做强约束) |
| followUp 按钮(send(textArg)) | 不带引用(引用只属于输入框草稿,原则三) |
| 移动端长按选择 vs 滚动 | selectionchange 稳定 300ms 才出浮层;触摸滚动清浮层 |
| 流式渲染中的 file:line | 预处理每次流式帧重跑,链接随流出现——无状态,天然幂等 |

## 8. 改动文件清单(施工顺序)

| # | 文件 | 改动 | 量 |
|---|------|------|----|
| 1 | `apps/web/src/lib/quote.ts` | 新建:FileQuote/serialize/extract/mdQuote/quoteLabel | ~90 行 |
| 2 | `pages/files/shared.tsx` | CodeLines 组件+source 态接入+openAt+选中行计算 | ~120 行 |
| 3 | `components/QuotePopover.tsx` | 新建:浮层交互 | ~100 行 |
| 4 | `pages/chat/shared.tsx` | QuoteChips+TurnView user 分支回显 | ~60 行 |
| 5 | `hooks/useChat.ts` | quotes 状态+send 序列化+还原+ogw:quote-add 监听 | ~30 行 |
| 6 | `components/Md.tsx` | FILE_LINE_RE 预处理+自定义 a | ~40 行 |
| 7 | `pages/chat/Desktop.tsx` + `Mobile.tsx` | ogw:open-file 监听+QuoteChips 挂载+openAt 接线 | ~40 行 |
| 8 | 全屏/侧栏滚动记忆 | sessionStorage 读写 | ~25 行 |

后端:**零改动**(D1-A 的直接收益)。

## 9. 测试计划

| 层 | 用例 |
|----|------|
| 单测(quote.ts) | 序列化/反解往返不变式(性质测:任意文本+任意引用组,extract(serialize(x)) === x);md 降级格式;2000 字符截断;嵌套防护 |
| 单测(CodeLines) | 行号渲染正确;select-none 行号列;highlight 类 |
| 组件测 | QuotePopover 出现/消失条件;QuoteChips 移除/回跳 dispatch |
| 实弹(CDP) | 预览选中→浮层→引用→发送→流水核对 prompt 含 Read 指令;assistant 消息点 file:line→面板开+行高亮;微信端收消息观感 |
| 回归 | `npx tsc -b` + `npm run lint` + `npm test`(115+新增)+ `npm run build` 五连全绿 |

## 10. 工作量与发版

- 预估 1.5–2 个会话工作日(1-3 纯函数先行,4-8 按依赖序)
- 发版:纯前端,build 即上线;走既有五连检查+发版纪律(半成品不 build)
- 可交互 HTML 原型:格式与决策点拍板后出(选中浮层+chips+链接跳转三场景)

---

*施工前等待:D1/D2/D3 拍板 + 原型确认。P1/P2 条目见总纲 §3.3/§4。*
