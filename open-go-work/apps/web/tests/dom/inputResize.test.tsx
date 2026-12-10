/** InputResizeBar 用例:拖把手的指针类型门控。
 *  背景(2026-12-11 手机实报):触摸上滑起点命中输入卡上缘通栏把手 →
 *  pointer capture 劫持整个手势 → 输入框被拖到 500px → 消息区被挤没 →
 *  触顶加载永不触发。修复:把手只认鼠标指针,触摸不吃。 */
import { cleanup, fireEvent, render } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { InputResizeBar } from "@/pages/chat/shared"

// jsdom 没实现 Pointer Capture API,stub 掉(组件会调 setPointerCapture)
;(Element.prototype as unknown as { setPointerCapture: (id: number) => void }).setPointerCapture =
  () => {}

afterEach(cleanup)

const mk = (): { onBase: ReturnType<typeof vi.fn>; bar: HTMLElement } => {
  const onBase = vi.fn()
  const ta = { current: null as HTMLTextAreaElement | null }
  const utils = render(
    <InputResizeBar textareaRef={ta as { current: HTMLTextAreaElement | null }} baseH={null} onBase={onBase} />,
  )
  const bar = utils.getByRole("separator") as HTMLElement
  return { onBase, bar }
}

const drag = (bar: HTMLElement, type: string, y0: number, y1: number) => {
  fireEvent(
    bar,
    new window.PointerEvent("pointerdown", { pointerType: type, clientY: y0, pointerId: 1, bubbles: true }),
  )
  fireEvent(
    bar,
    new window.PointerEvent("pointermove", { pointerType: type, clientY: y1, pointerId: 1, bubbles: true }),
  )
  fireEvent(
    bar,
    new window.PointerEvent("pointerup", { pointerType: type, clientY: y1, pointerId: 1, bubbles: true }),
  )
}

describe("InputResizeBar 指针类型门控", () => {
  it("触摸(touch)上滑:不得劫持手势、不得回调 onBase", () => {
    const { onBase, bar } = mk()
    drag(bar, "touch", 620, 160)
    expect(onBase).not.toHaveBeenCalled()
  })

  it("触笔(pen)同样不吃(与触摸同属直接操控)", () => {
    const { onBase, bar } = mk()
    drag(bar, "pen", 620, 160)
    expect(onBase).not.toHaveBeenCalled()
  })

  it("鼠标上拖:onBase 正常回调(回归保护,桌面调高不变)", () => {
    const { onBase, bar } = mk()
    drag(bar, "mouse", 620, 160)
    expect(onBase).toHaveBeenCalled()
  })
})
