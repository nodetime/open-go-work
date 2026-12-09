// 协议常量以此文件为准;服务端 Python 侧与节点侧均引用同一组数值。
export const PROTOCOL_VERSION = 1;

export const WS_PATH = "/api/open-workd/ws";

export const TIMING = {
  handshakeTimeoutSeconds: 10,
  signatureWindowSeconds: 60,
  heartbeatIntervalSeconds: 30,
  // 3 个心跳周期无消息即判定失联,容忍一次丢包加一次抖动。
  staleAfterSeconds: 90,
  reconnectBackoffInitialSeconds: 1,
  reconnectBackoffMaxSeconds: 60,
  reconnectJitterRatio: 0.2,
  enrollTokenTtlSeconds: 600,
} as const;

const MIB = 1024 * 1024;

export const STREAM_LIMITS = {
  segmentRollBytes: 64 * MIB,
  unackedBacklogMaxBytes: 256 * MIB,
  retentionDaysAfterAcked: 7,
} as const;

export const CONFIGURE_LIMITS = {
  maxConcurrencyMin: 1,
  maxConcurrencyMax: 8,
} as const;

export const ENROLL_NAME_MAX_LENGTH = 64;

export const ERROR_CODES = {
  unauthenticated: -32001,
  pathOutOfBounds: -32002,
  concurrencyFull: -32003,
  channelNotFound: -32004,
  versionIncompatible: -32005,
  harnessUnavailable: -32006,
  assessmentNotPassed: -32007,
  dockerUnavailable: -32008,
  deployFailed: -32009,
} as const;

// 仅测试用 doctor 伪造开关的线上标记:节点在 hello capabilities 中带 capability,
// 在评估 items 中带 itemId(注册请求无 capabilities 字段,只能走 items)。
// 控制面据此在默认配置下拒绝伪造评估,两侧必须同源,改名即破坏生产拒绝。
export const DOCTOR_FAKE = {
  capability: "doctor-fake",
  itemId: "doctor_fake",
} as const;

export const NODE_STATES = [
  "pending",
  "running",
  "waiting",
  "degraded",
  "failed",
  "stopping",
  "disabled",
  "stale",
] as const;
