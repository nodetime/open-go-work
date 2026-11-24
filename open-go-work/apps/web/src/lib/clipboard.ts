/** 剪贴板/拖放 → 暂存附件的纯转换(可单测)。
 *
 * 定案口径(2026-10-14):文本一律不拦截——浏览器默认进输入框,能粘
 * 多少粘多少;此处只管文件:截图自动命名、超限拒绝、其余原名透传。 */
export interface ClipboardResult {
  files: File[] // 进暂存 chips 的文件(截图已改名)
  rejects: string[] // 没接住的原因(超限),用于就地提示
}

const MAX_BYTES = 20 * 1024 * 1024 // 与后端 /upload 上限一致

/** 剪贴板截图的默认名(Chrome 系);真名截图(用户复制的文件)保留原名。 */
const ANON_IMAGE_NAMES = new Set(["image.png", "image.jpg", "image.jpeg", "image.gif"])

function stampName(now: Date, ext: string): string {
  const p = (n: number) => String(n).padStart(2, "0")
  return `截图_${String(now.getMonth() + 1).padStart(2, "0")}${p(now.getDate())}_${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}${ext}`
}

/** 从 DataTransfer(剪贴板/拖放同构)提取暂存文件。
 *  files 为空 = 纯文本粘贴,调用方不拦截(走默认行为)。 */
export function clipboardFiles(
  dt: { files: FileList | File[] } | null | undefined,
  now: Date = new Date(),
): ClipboardResult {
  const files: File[] = []
  const rejects: string[] = []
  if (!dt?.files?.length) return { files, rejects }
  for (const f of dt.files) {
    if (f.size > MAX_BYTES) {
      rejects.push(`${f.name || "(未命名)"} 超 20MB`)
      continue
    }
    const anonImage =
      f.type.startsWith("image/") &&
      (!f.name || ANON_IMAGE_NAMES.has(f.name.toLowerCase()))
    if (anonImage) {
      const ext = `.${(f.type.split("/")[1] || "png").replace("jpeg", "jpg")}`
      files.push(new File([f], stampName(now, ext), { type: f.type, lastModified: f.lastModified }))
    } else {
      files.push(f)
    }
  }
  return { files, rejects }
}
