import { z } from "zod";

// ed25519 公钥/nonce 为 32 字节、签名为 64 字节;标准 base64 带填充的长度固定,
// 用正则表达以便 JSON Schema 也携带该约束(Python 侧据此生成校验)。
export const BASE64_32_BYTES_PATTERN = "^[A-Za-z0-9+/]{43}=$";
export const BASE64_64_BYTES_PATTERN = "^[A-Za-z0-9+/]{86}==$";

export const base64Bytes32 = z.string().regex(new RegExp(BASE64_32_BYTES_PATTERN));
export const base64Bytes64 = z.string().regex(new RegExp(BASE64_64_BYTES_PATTERN));

export const ChallengeSchema = z.strictObject({
  type: z.literal("challenge"),
  nonce: base64Bytes32,
  server_time: z.int(),
});

export const AuthSchema = z.strictObject({
  type: z.literal("auth"),
  node_id: z.int(),
  nonce: z.string(),
  ts: z.int(),
  signature: base64Bytes64,
});

export const ReadySchema = z.strictObject({
  type: z.literal("ready"),
  node_id: z.int(),
});

export const RejectedSchema = z.strictObject({
  type: z.literal("rejected"),
  code: z.int(),
  message: z.string(),
});

export type Challenge = z.infer<typeof ChallengeSchema>;
export type Auth = z.infer<typeof AuthSchema>;
export type Ready = z.infer<typeof ReadySchema>;
export type Rejected = z.infer<typeof RejectedSchema>;

/** 签名载荷;两端必须逐字节一致,所以只在此处定义。 */
export function authPayload(nonce: string, nodeId: number, ts: number): string {
  return `${nonce}.${nodeId}.${ts}`;
}
