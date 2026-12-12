/** InputResizeBar 用例:输入框拖高手柄上「触摸」与「滚动」的分工。
 *
 *  经过两轮实报才定下来:
 *  - 2026-12-11:通栏薄条整条吃触摸,拇指上滑一起步就被 pointer capture 劫持 → 输入框被拖到
 *    500px、消息区被挤没、触顶加载永不触发。当时改成「只认鼠标」。
 *  - 2026-12-12:只认鼠标等于砍掉了手机上拖输入框的能力(用户实报「手指拖不动了」)。
 *  定案:触屏上只有中间那颗药丸吃触摸(两侧让给手势,由 index.css 按 pointer 分流,
 *  jsdom 不算 CSS 命中,这里只锁组件自己的行为:整条不吃触摸、药丸吃);药丸上拖动=调高,
 *  轻点=展开/收起。鼠标照旧整条可拖。算术见 tests/inputResize.test.ts。 */
import { cleanup, fireEvent, render } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { InputResizeBar } from "@/pages/chat/shared"
import { RESIZE_BASE_KEY } from "@/lib/inputResize"

// jsdom 没实现 Pointer Capture API,stub 掉(组件会调 setPointerCapture)
;(Element.prototype as unknown as { setPointerCapture: (id: number) => void }).setPointerCapture =
  () => {}

const NATURAL = 40

function mk(baseH: number | null = null) {
  const onBase = vi.fn()
  // 最小的 textarea 替身:组件只读 offsetHeight 与内容自然高
  const ta = { current: { offsetHeight: NATURAL, dataset: { naturalH: String(NATURAL) } } as unknown as HTMLTextAreaElement }
  const utils = render(<InputResizeBar textareaRef={ta} baseH={baseH} onBase={onBase} />)
  const strip = utils.getByRole("separator") as HTMLElement
  const pill = strip.querySelector(".input-resize-pill") as HTMLElement
  return { onBase, strip, pill }
}

const fire = (el: HTMLElement, type: string, pointerType: string, clientY: number) =>
  fireEvent(
    el,
    new window.PointerEvent(type, { pointerType, clientY, pointerId: 7, bubbles: true }),
  )

const gesture = (el: HTMLElement, pointerType: string, y0: number, y1: number) => {
  fire(el, "pointerdown", pointerType, y0)
  fire(el, "pointermove", pointerType, y1)
  fire(el, "pointerup", pointerType, y1)
}

beforeEach(() => localStorage.clear())
afterEach(cleanup)

describe("InputResizeBar:整条薄条不吃触摸(两侧让给上滑手势)", () => {
  it("触摸落在药丸之外:不拖、不回调(上滑加载历史不被劫持)", () => {
    const { onBase, strip } = mk()
    gesture(strip, "touch", 620, 160)
    expect(onBase).not.toHaveBeenCalled()
  })

  it("触笔同样不吃", () => {
    const { onBase, strip } = mk()
    gesture(strip, "pen", 620, 160)
    expect(onBase).not.toHaveBeenCalled()
  })

  it("触摸根本到不了整条以外的兄弟:结构上只有药丸这一处触摸入口", () => {
    const { strip, pill } = mk()
    expect(strip.querySelector(".touch-none")).toBe(pill)
  })
})

describe("InputResizeBar:药丸上手指可拖", () => {
  it("上拖 150:输入框高 150(位移过了阈值才算拖)", () => {
    const { onBase, pill } = mk()
    fire(pill, "pointerdown", "touch", 600)
    fire(pill, "pointermove", "touch", 597) // 3px:抖动,不算拖
    expect(onBase).not.toHaveBeenCalled()
    fire(pill, "pointermove", "touch", 450)
    fire(pill, "pointerup", "touch", 450)
    expect(onBase).toHaveBeenLastCalledWith(NATURAL + 150)
  })

  it("已展开时下拖到底:回到自动高度(null),不会比内容还矮", () => {
    const { onBase, pill } = mk(300)
    // 往下拖 = 坐标 y 增大
    fire(pill, "pointerdown", "touch", 300)
    fire(pill, "pointermove", "touch", 400)
    expect(onBase).toHaveBeenLastCalledWith(200)
    fire(pill, "pointermove", "touch", 600)
    fire(pill, "pointerup", "touch", 600)
    expect(onBase).toHaveBeenLastCalledWith(null)
  })

  it("没展开时下拖:保持自动,不回调出一个更矮的高度", () => {
    const { onBase, pill } = mk()
    gesture(pill, "touch", 600, 700)
    expect(onBase).toHaveBeenLastCalledWith(null)
  })
})

describe("InputResizeBar:轻点药丸展开/收起(手机上没有双击复位)", () => {
  it("自动高度时轻点:展开到视口的四成", () => {
    const { onBase, pill } = mk()
    gesture(pill, "touch", 600, 600)
    expect(onBase).toHaveBeenCalledTimes(1)
    expect(onBase).toHaveBeenCalledWith(Math.round(window.innerHeight * 0.4))
  })

  it("已展开时轻点:收起回自动", () => {
    const { onBase, pill } = mk(300)
    gesture(pill, "touch", 300, 300)
    expect(onBase).toHaveBeenLastCalledWith(null)
  })

  it("上次记住过高度:轻点展开回到那个高度", () => {
    localStorage.setItem(RESIZE_BASE_KEY, "260")
    const { onBase, pill } = mk()
    gesture(pill, "touch", 600, 600)
    expect(onBase).toHaveBeenCalledWith(260)
  })

  it("鼠标点一下整条不算轻点(桌面不引入意外行为)", () => {
    const { onBase, strip } = mk()
    gesture(strip, "mouse", 600, 600)
    expect(onBase).not.toHaveBeenCalled()
  })
})

describe("InputResizeBar:鼠标照旧整条可拖(桌面回归保护)", () => {
  it("整条上鼠标上拖:onBase 正常回调", () => {
    const { onBase, strip } = mk()
    gesture(strip, "mouse", 620, 500)
    expect(onBase).toHaveBeenCalledWith(NATURAL + 120)
  })

  it("鼠标从药丸上起拖也走整条,结果一致", () => {
    const { onBase, pill } = mk()
    gesture(pill, "mouse", 620, 500)
    expect(onBase).toHaveBeenLastCalledWith(NATURAL + 120)
  })

  it("双击复位:清掉记忆并回到自动", () => {
    localStorage.setItem(RESIZE_BASE_KEY, "300")
    const { onBase, strip } = mk(300)
    fireEvent.doubleClick(strip)
    expect(onBase).toHaveBeenCalledWith(null)
    expect(localStorage.getItem(RESIZE_BASE_KEY)).toBeNull()
  })
})
