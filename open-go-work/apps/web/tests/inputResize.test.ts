import assert from "node:assert/strict"
import { test } from "node:test"
import { readRememberedHeight, resizedHeight, toggledHeight } from "../src/lib/inputResize.ts"

/** 输入框拖高手柄:拖动只做增量,拖到底恢复自动;轻点在展开/自动间切换。 */
const vh = 800

test("dragging up grows the box by the distance dragged, within the viewport cap", () => {
  const start = { h: 96, min: 96 }
  assert.equal(resizedHeight(start, 120, vh), 216)
  assert.equal(resizedHeight({ h: 400, min: 96 }, 400, vh), 480, "上限=视口的 60%")
})

test("dragging down shrinks an expanded box and lands back on auto at the natural height", () => {
  const start = { h: 400, min: 96 }
  assert.equal(resizedHeight(start, -100, vh), 300)
  assert.equal(resizedHeight(start, -304, vh), null, "恰好回到自然高:等同自动")
  assert.equal(resizedHeight(start, -320, vh), null, "拖过自然高:恢复自动,不会比内容还矮")
  assert.equal(resizedHeight(start, -400, vh), null)
})

test("a box already at auto height cannot be dragged shorter", () => {
  assert.equal(resizedHeight({ h: 48, min: 48 }, -60, vh), null)
})

test("tapping toggles: auto → remembered height → auto", () => {
  assert.equal(toggledHeight(null, 48, vh, 300), 300)
  assert.equal(toggledHeight(300, 48, vh, 300), null)
})

test("tapping with no usable memory expands to a sensible share of the viewport", () => {
  assert.equal(toggledHeight(null, 48, vh, null), 320, "视口的 40%")
  assert.equal(toggledHeight(null, 48, 300, null), 128, "小屏:视口 40% 不够时,至少比自然高多 80")
  assert.equal(toggledHeight(null, 200, 300, null), 180, "但不超过视口的 60%")
  assert.equal(toggledHeight(null, 260, 300, 100), 180, "记忆值比自然高还小:不采用,按视口比例")
})

test("remembered height is read leniently", () => {
  assert.equal(readRememberedHeight("300"), 300)
  assert.equal(readRememberedHeight(null), null)
  assert.equal(readRememberedHeight(""), null)
  assert.equal(readRememberedHeight("abc"), null)
  assert.equal(readRememberedHeight("-5"), null)
})
