import { z } from "zod";
import { CONFIGURE_LIMITS, NODE_STATES } from "./constants.ts";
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
  assessment: AssessmentSchema,
});
export const NodeHelloResultSchema = z.strictObject({
  accepted: z.literal(true),
  server_time: z.int(),
});

export const NodeHeartbeatParamsSchema = z.strictObject({
  state: NodeStateSchema,
  active_channels: z.int(),
  max_concurrency: z.int(),
  load: z.tuple([z.number(), z.number(), z.number()]),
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
} as const satisfies Record<string, { kind: MethodKind; direction: MethodDirection }>;

export type MethodName = keyof typeof METHODS;
