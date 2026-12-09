import type { ZodType } from "zod";
import { AssessmentSchema } from "./assessment.ts";
import { EnrollRequestSchema, EnrollResponseSchema, EnrollTokenRequestSchema, EnrollTokenResponseSchema } from "./enroll.ts";
import { ErrorResponseSchema, NotificationSchema, RequestSchema, SuccessResponseSchema } from "./envelope.ts";
import { AuthSchema, ChallengeSchema, ReadySchema, RejectedSchema } from "./handshake.ts";
import * as methods from "./methods.ts";

// 导出 JSON Schema 与测试共用的「名称 -> schema」表;名称即 $defs 键,Python 侧按此生成模型。
export const SCHEMA_REGISTRY: Record<string, ZodType> = {
  Request: RequestSchema,
  Notification: NotificationSchema,
  SuccessResponse: SuccessResponseSchema,
  ErrorResponse: ErrorResponseSchema,
  Challenge: ChallengeSchema,
  Auth: AuthSchema,
  Ready: ReadySchema,
  Rejected: RejectedSchema,
  Assessment: AssessmentSchema,
  NodeState: methods.NodeStateSchema,
  EnrollTokenRequest: EnrollTokenRequestSchema,
  EnrollTokenResponse: EnrollTokenResponseSchema,
  EnrollRequest: EnrollRequestSchema,
  EnrollResponse: EnrollResponseSchema,
  NodeHelloParams: methods.NodeHelloParamsSchema,
  NodeHelloResult: methods.NodeHelloResultSchema,
  NodeHeartbeatParams: methods.NodeHeartbeatParamsSchema,
  NodeAssessParams: methods.NodeAssessParamsSchema,
  NodeAssessResult: methods.NodeAssessResultSchema,
  GovDisconnectParams: methods.GovDisconnectParamsSchema,
  GovDisconnectResult: methods.GovDisconnectResultSchema,
  GovRevokeParams: methods.GovRevokeParamsSchema,
  GovRevokeResult: methods.GovRevokeResultSchema,
  GovConfigureParams: methods.GovConfigureParamsSchema,
  GovConfigureResult: methods.GovConfigureResultSchema,
  StreamAckParams: methods.StreamAckParamsSchema,
  StreamResumeParams: methods.StreamResumeParamsSchema,
  StreamResumeResult: methods.StreamResumeResultSchema,
  SessionOutputParams: methods.SessionOutputParamsSchema,
};
