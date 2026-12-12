/** 根错误边界:渲染或懒加载抛错时给一张能读懂的卡,而不是白屏。
 *  compact=true 用在单个视图外(一个页面坏了不连累整个应用),否则兜整个应用。 */
import { Component, type ErrorInfo, type ReactNode } from "react"

interface Props {
  children: ReactNode
  compact?: boolean
}

interface State {
  error: Error | null
}

export class RootErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("[open-go-work] 页面渲染出错", error, info.componentStack)
  }

  render(): ReactNode {
    if (!this.state.error) return this.props.children
    const detail = (this.state.error.message || String(this.state.error)).slice(0, 220)
    const card = (
      <div className="w-full max-w-sm rounded-lg border border-border bg-card p-5 text-center shadow-xl">
        <div className="text-sm font-semibold">这块内容没能加载出来</div>
        <p className="mt-1.5 break-all text-xs leading-relaxed text-muted-foreground">{detail}</p>
        <p className="mt-1 text-[11px] text-muted-foreground/70">
          多半是服务刚更新过、页面还停在旧版本;刷新即可。
        </p>
        <div className="mt-3 flex justify-center gap-2">
          <button
            onClick={() => this.setState({ error: null })}
            className="h-8 rounded-md border border-border px-3 text-xs hover:bg-muted"
          >
            重试
          </button>
          <button
            onClick={() => location.reload()}
            className="h-8 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground"
          >
            刷新页面
          </button>
        </div>
      </div>
    )
    return this.props.compact ? (
      <div className="flex min-h-60 items-center justify-center p-4">{card}</div>
    ) : (
      <div className="flex min-h-dvh items-center justify-center bg-sidebar p-4">{card}</div>
    )
  }
}
