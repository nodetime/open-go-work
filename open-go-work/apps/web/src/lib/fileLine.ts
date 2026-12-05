/** file:line 链接化纯函数层(P0-4,§5.1):消息/文档里的「路径.扩展名:行号」
 *  死文本 → 可点 markdown 链接(#ogw-open: 假协议,点击在 Md.tsx 里转
 *  ogw:open-file 事件桥)。渲染前对整段文本预处理,流式每帧重跑——纯正则
 *  无状态,同输入必同输出;fenced code 块内的路径是数据不是导航,跳过
 *  不替换(原则五不越界)。纯函数落 .ts 才能被 node --test 直测
 *  (JSX 进不了 node --test),组件接线在 Md.tsx。 */

/** §5.1 给定模式:路径段 [A-Za-z0-9_./-](首字符不含 ./-,防吃进相对前缀),
 *  扩展名 1-4 字母,行号 1-5 位。无扩展名 / 超长扩展名 / URL 裸冒号端口
 *  (http://host:5199)均不命中。 */
export const FILE_LINE_RE = /([A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z]{1,4}):(\d{1,5})/g

/** 单处替换:file:line → [path:line](#ogw-open:path:line)。
 *  路径字符集天然是合法 markdown 链接目标(无空格/括号),无需转义。 */
const toLink = (_m: string, path: string, line: string) => `[${path}:${line}](#ogw-open:${path}:${line})`

/** 链接化:按 ``` 围栏逐行切状态(允许围栏行带语言标注/缩进),仅非代码段
 *  替换;未闭合围栏(流式帧里代码块刚开头)之后的内容按代码处理。 */
export function linkifyFileLine(text: string): string {
  const out: string[] = []
  let inCode = false
  for (const line of text.split("\n")) {
    if (line.trimStart().startsWith("```")) {
      inCode = !inCode
      out.push(line)
      continue
    }
    out.push(inCode ? line : line.replace(FILE_LINE_RE, toLink))
  }
  return out.join("\n")
}
