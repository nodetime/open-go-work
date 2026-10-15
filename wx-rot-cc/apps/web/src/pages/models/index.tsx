import { useIsMobile } from "@/hooks/useIsMobile"
import { ModelsDesktop } from "./Desktop"
import { ModelsMobile } from "./Mobile"

/** 模型页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 ModelsPage 导出不变。 */
export function ModelsPage({ onChanged }: { onChanged?: () => void }) {
  const isMobile = useIsMobile()
  return isMobile ? <ModelsMobile onChanged={onChanged} /> : <ModelsDesktop onChanged={onChanged} />
}
