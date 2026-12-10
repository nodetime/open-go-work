import { z } from "zod";
import { ENROLL_LABELS, ENROLL_NAME_MAX_LENGTH, WS_PATH } from "./constants.ts";
import { AssessmentSchema } from "./assessment.ts";
import { base64Bytes32 } from "./handshake.ts";

const NAME_PATTERN = /^[A-Za-z0-9._-]+$/;
const nodeName = z.string().min(1).max(ENROLL_NAME_MAX_LENGTH).regex(NAME_PATTERN);

export const EnrollTokenRequestSchema = z.strictObject({ name: nodeName });

export const EnrollTokenResponseSchema = z.strictObject({
  token: z.string(),
  expires_at: z.iso.datetime({ offset: true }),
});

export const EnrollRequestSchema = z.strictObject({
  token: z.string(),
  name: nodeName,
  public_key: base64Bytes32,
  assessment: AssessmentSchema,
  label: z.enum(ENROLL_LABELS).optional(),
});

export const EnrollResponseSchema = z.strictObject({
  node_id: z.int(),
  ws_path: z.literal(WS_PATH),
});
