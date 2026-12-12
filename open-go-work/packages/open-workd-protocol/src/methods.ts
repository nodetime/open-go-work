import { z } from "zod";
import {
  CHANNEL_PATTERN,
  CONFIGURE_LIMITS,
  FS_ENTRY_KINDS,
  FS_LIST_DEPTH_MAX,
  FS_LIST_DEPTH_MIN,
  FS_READ_MAX_BYTES,
  FS_WRITE_MODES,
  MODEL_SOURCES,
  NODE_STATES,
  PTY_ID_PATTERN,
  SESSION_ID_PATTERN,
  SESSION_SIGNALS,
  SHA256_PATTERN,
  TRANSCRIPT_LIST_MAX_FILES,
  TRANSCRIPT_REL_PATTERN,
  TUNNEL_TARGETS,
} from "./constants.ts";
import { AssessmentSchema } from "./assessment.ts";

export const NodeStateSchema = z.enum(NODE_STATES);

// 用工厂而非共享实例:导出时每个具名 schema 必须是独立对象,否则 $defs 会把别名折叠成 $ref。
const emptyParams = () => z.strictObject({});
const okResult = () => z.strictObject({ ok: z.literal(true) });

export const NodeHelloParamsSchema = z.strictObject({
  protocol_version: z.int(),
  open_workd_version: z.string(),
  os: z.string(),
  arch: z.string(),
  node_runtime: z.string(),
  capabilities: z.array(z.string()),
  channels: z.array(z.strictObject({ channel: z.string(), max_seq: z.int() })),
  session_inventory: z.strictObject({ running: z.array(z.string()), pending_exit: z.array(z.string()) }).optional(),
  assessment: AssessmentSchema,
  work_dirs: z.array(z.string().min(1)).optional(),
});
export const NodeHelloResultSchema = z.strictObject({
  accepted: z.literal(true),
  server_time: z.int(),
});

// 内存快照(字节)。可选:旧节点不带,控制面显示"未上报";available 取系统可用内存而非空闲页。
export const NodeMemorySchema = z.strictObject({
  total_bytes: z.int().min(0),
  available_bytes: z.int().min(0),
  process_rss_bytes: z.int().min(0),
});

export const NodeHeartbeatParamsSchema = z.strictObject({
  state: NodeStateSchema,
  active_channels: z.int(),
  max_concurrency: z.int(),
  load: z.tuple([z.number(), z.number(), z.number()]),
  memory: NodeMemorySchema.optional(),
});

export const NodeAssessParamsSchema = emptyParams();
export const NodeAssessResultSchema = z.strictObject({ ...AssessmentSchema.shape });

export const GovDisconnectParamsSchema = z.strictObject({ reason: z.string().optional() });
export const GovDisconnectResultSchema = okResult();

export const GovRevokeParamsSchema = emptyParams();
export const GovRevokeResultSchema = okResult();

export const GovConfigureParamsSchema = z.strictObject({
  max_concurrency: z
    .int()
    .min(CONFIGURE_LIMITS.maxConcurrencyMin)
    .max(CONFIGURE_LIMITS.maxConcurrencyMax)
    .optional(),
  work_dirs: z.array(z.string()).optional(),
  inherit_local_resources: z.boolean().optional(),
  model_source: z.enum(MODEL_SOURCES).optional(),
});
export const GovConfigureResultSchema = okResult();

export const StreamAckParamsSchema = z.strictObject({
  channel: z.string(),
  seq: z.int().min(0),
});

export const StreamResumeParamsSchema = z.strictObject({
  channel: z.string(),
  after_seq: z.int().min(0),
});
export const StreamResumeResultSchema = z.strictObject({ replayed: z.int() });

export const SessionOutputParamsSchema = z.strictObject({
  channel: z.string(),
  seq: z.int().min(1),
  ts: z.int(),
  data: z.string(),
});

// ---------------------------------------------------------------- 协议 v2:远端执行
const channelName = () => z.string().regex(new RegExp(CHANNEL_PATTERN));
const ptyId = () => z.string().regex(new RegExp(PTY_ID_PATTERN));
const sha256Hex = () => z.string().regex(new RegExp(SHA256_PATTERN));
const sessionId = () => z.string().regex(new RegExp(SESSION_ID_PATTERN));
const transcriptRel = () => z.string().regex(new RegExp(TRANSCRIPT_REL_PATTERN));
const stringMap = () => z.record(z.string(), z.string());
// 路径一律是节点上的绝对路径;Windows 节点的盘符路径也合法,故这里只要求非空,绝对性由节点校验。
const nodePath = () => z.string().min(1);
const terminalSize = () => z.int().min(1);

export const SessionStartParamsSchema = z.strictObject({
  channel: channelName(),
  cwd: nodePath(),
  claude_args: z.array(z.string()),
  env: stringMap(),
  model_source: z.enum(MODEL_SOURCES),
  resume_session_id: z.string().optional(),
});
export const SessionStartResultSchema = z.strictObject({ pid: z.int() });

export const SessionInputParamsSchema = z.strictObject({ channel: channelName(), data: z.string() });

export const SessionSignalParamsSchema = z.strictObject({
  channel: channelName(),
  signal: z.enum(SESSION_SIGNALS),
});
export const SessionSignalResultSchema = okResult();

export const SessionCloseStdinParamsSchema = z.strictObject({ channel: channelName() });

export const SessionExitParamsSchema = z.strictObject({
  channel: channelName(),
  code: z.int().nullable(),
  signal: z.string().nullable(),
  stderr_tail: z.string(),
});

export const FsEntrySchema = z.strictObject({
  name: z.string(),
  path: nodePath(),
  kind: z.enum(FS_ENTRY_KINDS),
  size: z.int().min(0),
  mtime_ms: z.int().min(0),
});

export const FsListParamsSchema = z.strictObject({
  path: nodePath(),
  depth: z.int().min(FS_LIST_DEPTH_MIN).max(FS_LIST_DEPTH_MAX).optional(),
});
export const FsListResultSchema = z.strictObject({ entries: z.array(FsEntrySchema) });

export const FsStatParamsSchema = z.strictObject({ path: nodePath() });
export const FsStatResultSchema = z.strictObject({ ...FsEntrySchema.shape });

export const FsReadParamsSchema = z.strictObject({
  path: nodePath(),
  offset: z.int().min(0).optional(),
  length: z.int().min(1).max(FS_READ_MAX_BYTES).optional(),
});
export const FsReadResultSchema = z.strictObject({
  data_base64: z.string(),
  total_size: z.int().min(0),
});

export const FsWriteParamsSchema = z.strictObject({
  path: nodePath(),
  data_base64: z.string(),
  mode: z.enum(FS_WRITE_MODES),
});
export const FsWriteResultSchema = okResult();

export const FsMkdirParamsSchema = z.strictObject({ path: nodePath() });
export const FsMkdirResultSchema = okResult();

export const FsRemoveParamsSchema = z.strictObject({ path: nodePath(), recursive: z.boolean() });
export const FsRemoveResultSchema = okResult();

export const FsRenameParamsSchema = z.strictObject({ from: nodePath(), to: nodePath() });
export const FsRenameResultSchema = okResult();

// 会话转录(CC 写在节点 <配置目录>/projects/ 下,不在 work_dirs 里):只按 cwd + 会话 id 定位,
// 路径由节点自己拼,cwd 仍须在 work_dirs 内。读是增量的(offset),写只有一种:核对大小后截断主转录。
export const TranscriptFileSchema = z.strictObject({
  rel: transcriptRel(),
  size: z.int().min(0),
  mtime_ms: z.int().min(0),
});

export const TranscriptListParamsSchema = z.strictObject({ cwd: nodePath(), session_id: sessionId() });
export const TranscriptListResultSchema = z.strictObject({
  files: z.array(TranscriptFileSchema).max(TRANSCRIPT_LIST_MAX_FILES),
  truncated: z.boolean(),
});

export const TranscriptReadParamsSchema = z.strictObject({
  cwd: nodePath(),
  session_id: sessionId(),
  rel: transcriptRel(),
  offset: z.int().min(0),
  length: z.int().min(1).max(FS_READ_MAX_BYTES),
});
export const TranscriptReadResultSchema = z.strictObject({
  data_base64: z.string(),
  total_size: z.int().min(0),
});

export const TranscriptTruncateParamsSchema = z.strictObject({
  cwd: nodePath(),
  session_id: sessionId(),
  expected_size: z.int().min(0),
  length: z.int().min(0),
});
export const TranscriptTruncateResultSchema = okResult();

export const PtyOpenParamsSchema = z.strictObject({
  pty_id: ptyId(),
  cwd: nodePath(),
  cols: terminalSize(),
  rows: terminalSize(),
});
export const PtyOpenResultSchema = okResult();

export const PtyInputParamsSchema = z.strictObject({ pty_id: ptyId(), data_base64: z.string() });

export const PtyResizeParamsSchema = z.strictObject({
  pty_id: ptyId(),
  cols: terminalSize(),
  rows: terminalSize(),
});

export const PtyCloseParamsSchema = z.strictObject({ pty_id: ptyId() });
export const PtyCloseResultSchema = okResult();

export const PtyOutputParamsSchema = z.strictObject({ pty_id: ptyId(), data_base64: z.string() });

export const PtyExitParamsSchema = z.strictObject({ pty_id: ptyId(), code: z.int() });

export const GitRunParamsSchema = z.strictObject({
  cwd: nodePath(),
  args: z.array(z.string()),
  timeout_ms: z.int().min(1).optional(),
});
export const GitRunResultSchema = z.strictObject({
  code: z.int(),
  stdout: z.string(),
  stderr: z.string(),
});

export const TunnelRequestParamsSchema = z.strictObject({
  stream_id: z.string().min(1),
  target: z.enum(TUNNEL_TARGETS),
  method: z.string().min(1),
  path: z.string().min(1),
  headers: stringMap(),
  body_base64: z.string(),
});
export const TunnelRequestResultSchema = z.strictObject({
  status: z.int(),
  headers: stringMap(),
});

export const TunnelChunkParamsSchema = z.strictObject({
  stream_id: z.string().min(1),
  seq: z.int().min(0),
  data_base64: z.string(),
});

export const TunnelEndParamsSchema = z.strictObject({
  stream_id: z.string().min(1),
  error: z.string().optional(),
});

// Node -> control plane: the local HTTP client went away, stop the upstream and free the stream slot.
export const TunnelCancelParamsSchema = z.strictObject({
  stream_id: z.string().min(1),
});

// ---- Claude Code 就地安装/升级(2026-12-12) ----
// 「会启动哪个 claude」只有节点知道(claude_command ?? PATH),所以查找、安装、升级
// 都在节点上做,控制面只读状态、展示进度。
/** install_kind: none=未安装;managed=平台目录(~/.open-workd 下);npm_global=节点自带的 npm 全局安装;
 *  native=官方原生安装器;unknown=找到但认不出安装方式(不自动升级,避免装出第二份)。 */
export const ClaudeUpgradeJobSchema = z.strictObject({
  state: z.enum(["running", "done", "failed"]),
  started_at_ms: z.int().min(0),
  finished_at_ms: z.int().min(0).nullable(),
  /** 尾部日志(有上限);跟随方按 lines_total 算增量,不受裁剪影响。 */
  lines: z.array(z.string()),
  /** 累计产出过的行数,只增不减。 */
  lines_total: z.int().min(0),
  before_version: z.string().nullable(),
  after_version: z.string().nullable(),
  changed: z.boolean(),
  error: z.string().nullable(),
});

export const ClaudeInfoSchema = z.strictObject({
  found: z.boolean(),
  command: z.string(),
  bin: z.string().nullable(),
  version: z.string().nullable(),
  install_kind: z.enum(["none", "managed", "npm_global", "native", "unknown"]),
  prefix: z.string().nullable(),
  job: ClaudeUpgradeJobSchema.nullable(),
});

export const ClaudeInspectParamsSchema = emptyParams();
export const ClaudeInspectResultSchema = ClaudeInfoSchema;
export const ClaudeUpgradeParamsSchema = emptyParams();
export const ClaudeUpgradeResultSchema = ClaudeInfoSchema;

export const PacksManifestParamsSchema = emptyParams();
export const PacksManifestResultSchema = z.strictObject({
  packs: z.array(z.strictObject({ name: z.string().min(1), sha256: sha256Hex() })),
});

export const PacksPutParamsSchema = z.strictObject({
  name: z.string().min(1),
  sha256: sha256Hex(),
  files: z.array(
    z.strictObject({ path: z.string().min(1), data_base64: z.string(), mode: z.int().min(0) }),
  ),
});
export const PacksPutResultSchema = okResult();

export type MethodKind = "request" | "notification";
export type MethodDirection = "up" | "down" | "both";

export const METHODS = {
  "node.hello": { kind: "request", direction: "up" },
  "node.heartbeat": { kind: "notification", direction: "up" },
  "node.assess": { kind: "request", direction: "down" },
  "gov.disconnect": { kind: "request", direction: "down" },
  "gov.revoke": { kind: "request", direction: "down" },
  "gov.configure": { kind: "request", direction: "down" },
  "stream.ack": { kind: "notification", direction: "down" },
  "stream.resume": { kind: "request", direction: "down" },
  "session.output": { kind: "notification", direction: "up" },
  "session.start": { kind: "request", direction: "down" },
  "session.input": { kind: "notification", direction: "down" },
  "session.signal": { kind: "request", direction: "down" },
  "session.close_stdin": { kind: "notification", direction: "down" },
  "session.exit": { kind: "notification", direction: "up" },
  "fs.list": { kind: "request", direction: "down" },
  "fs.stat": { kind: "request", direction: "down" },
  "fs.read": { kind: "request", direction: "down" },
  "fs.write": { kind: "request", direction: "down" },
  "fs.mkdir": { kind: "request", direction: "down" },
  "fs.remove": { kind: "request", direction: "down" },
  "fs.rename": { kind: "request", direction: "down" },
  "transcript.list": { kind: "request", direction: "down" },
  "transcript.read": { kind: "request", direction: "down" },
  "transcript.truncate": { kind: "request", direction: "down" },
  "pty.open": { kind: "request", direction: "down" },
  "pty.input": { kind: "notification", direction: "down" },
  "pty.resize": { kind: "notification", direction: "down" },
  "pty.close": { kind: "request", direction: "down" },
  "pty.output": { kind: "notification", direction: "up" },
  "pty.exit": { kind: "notification", direction: "up" },
  "git.run": { kind: "request", direction: "down" },
  "claude.inspect": { kind: "request", direction: "down" },
  "claude.upgrade": { kind: "request", direction: "down" },
  "tunnel.request": { kind: "request", direction: "up" },
  "tunnel.chunk": { kind: "notification", direction: "down" },
  "tunnel.end": { kind: "notification", direction: "down" },
  "tunnel.cancel": { kind: "notification", direction: "up" },
  "packs.manifest": { kind: "request", direction: "down" },
  "packs.put": { kind: "request", direction: "down" },
} as const satisfies Record<string, { kind: MethodKind; direction: MethodDirection }>;

export type MethodName = keyof typeof METHODS;
