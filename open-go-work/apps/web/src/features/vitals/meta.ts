/** 命脉灯元数据(ADR-005:一进一出——微信通道/OSS 交付;红灯=断命脉)。
 *  概览退役后灯位下沉左栏底部(IA 六定稿),纯函数从 overview/shared.ts
 *  迁入本纯模块;hook(useVitals 轮询)在 hooks/useVitals.ts,不与元数据混居。 */
export interface Vitals {
  wechat: "ok" | "bad"
  oss: { state: "ok" | "invalid" | "blocked" | "unset" | "unknown"; detail: string }
}

/** 灯位派生:微信通道 / OSS 交付,红灯时附备注文案。 */
export function vitalLamps(v: Vitals | null) {
  return [
    { key: "微信通道", ok: v?.wechat === "ok", note: v?.wechat === "ok" ? "接单中" : "离线" },
    { key: "OSS 交付", ok: v?.oss.state === "ok", note: v ? v.oss.state : "…" },
  ]
}
