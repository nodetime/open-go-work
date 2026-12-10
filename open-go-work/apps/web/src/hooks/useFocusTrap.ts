/** 模态层的焦点管理:打开时把焦点送进来、Tab 在层内循环、Esc 交给调用方、关闭后把焦点还回去。
 *  键盘处理挂在容器的 onKeyDown 上而不是 document:嵌套的层(对话框里再弹确认)由内层先处理并
 *  阻止冒泡,外层不会误判边界。 */
import { useCallback, useEffect, useRef, type KeyboardEvent, type RefObject } from "react"

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), summary'

export interface UseFocusTrapOptions {
  active: boolean
  /** 打开时默认聚焦的元素;不给则保留层内已有焦点,否则聚焦容器本身 */
  initialFocus?: RefObject<HTMLElement | null>
  onEscape?: () => void
}

export interface FocusTrap<T extends HTMLElement> {
  ref: RefObject<T | null>
  onKeyDown: (event: KeyboardEvent<T>) => void
}

function focusables(container: HTMLElement): HTMLElement[] {
  // 不可见的(折叠区、display:none)不参与循环,否则 Tab 会「消失」一拍
  return [...container.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((node) => node.getClientRects().length > 0)
}

export function useFocusTrap<T extends HTMLElement>({ active, initialFocus, onEscape }: UseFocusTrapOptions): FocusTrap<T> {
  const ref = useRef<T | null>(null)
  const onEscapeRef = useRef(onEscape)
  useEffect(() => {
    onEscapeRef.current = onEscape
  })

  useEffect(() => {
    if (!active) return
    const container = ref.current
    if (!container) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const preferred = initialFocus?.current
    if (preferred) preferred.focus()
    else if (!container.contains(document.activeElement)) container.focus()
    return () => {
      // 触发元素可能已随状态切换卸载(例如重装后按钮消失),只在它还在页面上时归还
      if (previous?.isConnected) previous.focus()
    }
  }, [active, initialFocus])

  const onKeyDown = useCallback((event: KeyboardEvent<T>) => {
    const container = ref.current
    if (!container) return
    if (event.key === "Escape" && onEscapeRef.current) {
      event.stopPropagation()
      event.preventDefault()
      onEscapeRef.current()
      return
    }
    if (event.key !== "Tab") return
    event.stopPropagation()
    const nodes = focusables(container)
    const first = nodes[0]
    const last = nodes[nodes.length - 1]
    if (!first || !last) {
      event.preventDefault()
      return
    }
    const current = document.activeElement
    if (event.shiftKey && (current === first || current === container)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && current === last) {
      event.preventDefault()
      first.focus()
    }
  }, [])

  return { ref, onKeyDown }
}
