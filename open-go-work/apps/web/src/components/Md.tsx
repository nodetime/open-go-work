/** Markdown 渲染入口:重依赖(streamdown + shiki + parse5 等约 750KB 源码)按需加载,不进首屏主包。
 *
 *  加载完成前先以纯文本占位(保留换行),避免整块空白;chunk 加载后浏览器缓存,二次进入无闪烁。
 *  真正的渲染实现与品牌主题在 MdRenderer.tsx。 */
import { Suspense, lazy } from "react"

const MdRenderer = lazy(() => import("./MdRenderer").then((m) => ({ default: m.Md })))

export function Md({ text, className }: { text: string; className?: string }) {
  return (
    <Suspense fallback={<div className={`${className ?? ""} whitespace-pre-wrap`}>{text}</div>}>
      <MdRenderer text={text} className={className} />
    </Suspense>
  )
}
