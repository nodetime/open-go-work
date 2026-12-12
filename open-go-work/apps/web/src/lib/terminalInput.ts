/** 触屏设备的终端输入模型(纯函数,tests/terminalInput.test.ts 直测)。

手机上直接往 xterm 的隐藏输入口里打字很脆:键盘一收焦点就丢、输入法的拼音会漏进 shell、
打到一半点附加键前面半截就断。所以触屏上终端只负责显示,打字走一条真实的输入栏(draft),
由这里决定什么时候把 draft 送进终端:
  - 回车:整行发出(多行文本按「粘贴」送进去、不执行,由用户看过再回车)
  - 附加键:先把 draft 原样送进终端(不带回车),再发按键——补全、历史都是 shell 对这半截的响应
  - 转直输:draft 交给 shell,之后 keystroke 直达终端
任何时刻「半截命令」只存在一个地方:要么在输入栏,要么已经在 shell 的行缓冲里。 */
export type InputAction =
  | { type: "enter" }
  | { type: "key"; seq: string }
  | { type: "direct" }

export interface InputResult {
  /** 依次送进终端的字节序列 */
  send: string[]
  /** 送完之后输入栏剩下的内容 */
  draft: string
}

const BRACKETED_PASTE_START = "\x1b[200~"
const BRACKETED_PASTE_END = "\x1b[201~"

export function inputAction(draft: string, action: InputAction): InputResult {
  const text = draft.replace(/\r?\n$/, "")
  if (action.type === "enter") {
    if (/[\r\n]/.test(text)) {
      // 多行:按粘贴送入(行不会被逐条执行),输入栏清空;要不要执行由用户看过后再回车决定
      return { send: [BRACKETED_PASTE_START + text + BRACKETED_PASTE_END], draft: "" }
    }
    return { send: [`${text}\r`], draft: "" }
  }
  if (action.type === "key") {
    return text ? { send: [text, action.seq], draft: "" } : { send: [action.seq], draft: "" }
  }
  return text ? { send: [text], draft: "" } : { send: [], draft: "" }
}
