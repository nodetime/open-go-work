// 协议常量以此文件为准;服务端 Python 侧与节点侧均引用同一组数值。
export const PROTOCOL_VERSION = 2;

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

// 节点标签:local 为同机自动接入的本机节点,remote 为用户手工接入的远端机器。
export const ENROLL_LABELS = ["local", "remote"] as const;

export const FS_READ_MAX_BYTES = 8 * MIB;
// 单个技能包(整目录)体积上限:控制面下发前与节点落盘前各校验一次。
export const PACK_MAX_BYTES = 32 * MIB;
export const FS_LIST_DEPTH_MIN = 1;
export const FS_LIST_DEPTH_MAX = 3;

// 通道名沿用流日志的目录安全规则:仅字母数字与 ._-,防止路径穿越。
export const CHANNEL_PATTERN = "^[A-Za-z0-9._-]{1,128}$";
export const PTY_ID_PATTERN = "^[A-Za-z0-9._-]{1,64}$";
export const SHA256_PATTERN = "^[0-9a-f]{64}$";

// CC 会话 id(转录文件名主干)只收 UUID:节点据此在自己的转录目录里拼路径,控制面无从点名任意文件。
export const SESSION_ID_PATTERN = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$";
// 会话转录区内的相对路径:主转录 <sid>.jsonl,或会话目录 <sid>/ 下的文件(子代理、workflow 产物)。
// 每段以字母数字或下划线开头,`.` 与 `..` 段无从出现;前缀等于本次请求的 session_id 由节点核对。
export const TRANSCRIPT_REL_PATTERN = "^[0-9a-fA-F-]{36}(\\.jsonl|(/[A-Za-z0-9_][A-Za-z0-9._-]*)+)$";
// 单个会话转录区最多列出的文件数;超出时结果带 truncated,控制面据此知道列表不全。
export const TRANSCRIPT_LIST_MAX_FILES = 2000;

export const MODEL_SOURCES = ["gateway", "subscription"] as const;
export const TUNNEL_TARGETS = ["gateway", "approvals"] as const;
export const SESSION_SIGNALS = ["SIGINT", "SIGTERM", "SIGKILL"] as const;
export const FS_WRITE_MODES = ["create", "overwrite"] as const;
export const FS_ENTRY_KINDS = ["file", "dir", "symlink"] as const;

// 与控制面 GitOps(infrastructure/gitops.py)实际执行的子命令一一对应;节点据此拒绝清单外的子命令。
// 新增能力必须先在控制面落地再加入此处,不预留。
export const GIT_ALLOWED_SUBCOMMANDS = [
  "rev-parse",
  "init",
  "remote",
  "ls-remote",
  "fetch",
  "checkout",
  "branch",
  "status",
  "diff",
  "add",
  "commit",
  "log",
  "clean",
  "push",
  "pull",
] as const;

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
  // 截断前核对的转录大小与现状不符:核对之后又有写入,截断点已失效,控制面须重新同步后再决定。
  transcriptChanged: -32010,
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
