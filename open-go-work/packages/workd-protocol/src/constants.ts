// 协议常量以此文件为准;服务端 Python 侧与节点侧均引用同一组数值。
export const PROTOCOL_VERSION = 1;

export const WS_PATH = "/api/workd/ws";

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
