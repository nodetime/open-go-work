import { z } from "zod";

export const JSONRPC_VERSION = "2.0";

const params = z.record(z.string(), z.unknown());

export const RequestSchema = z.strictObject({
  jsonrpc: z.literal(JSONRPC_VERSION),
  id: z.string().min(1),
  method: z.string().min(1),
  params,
});

export const NotificationSchema = z.strictObject({
  jsonrpc: z.literal(JSONRPC_VERSION),
  method: z.string().min(1),
  params,
});

export const SuccessResponseSchema = z.strictObject({
  jsonrpc: z.literal(JSONRPC_VERSION),
  id: z.string().min(1),
  result: z.unknown(),
});

export const ErrorResponseSchema = z.strictObject({
  jsonrpc: z.literal(JSONRPC_VERSION),
  // JSON-RPC 2.0 规定无法解析请求时 id 为 null。
  id: z.string().min(1).nullable(),
  error: z.strictObject({
    code: z.int(),
    message: z.string(),
    data: z.unknown().optional(),
  }),
});

export type Request = z.infer<typeof RequestSchema>;
export type Notification = z.infer<typeof NotificationSchema>;
export type SuccessResponse = z.infer<typeof SuccessResponseSchema>;
export type ErrorResponse = z.infer<typeof ErrorResponseSchema>;
