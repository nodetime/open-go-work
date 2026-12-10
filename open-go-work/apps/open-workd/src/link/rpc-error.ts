import type { ZodType } from "zod";

export const JSONRPC_INVALID_REQUEST = -32600;
export const JSONRPC_METHOD_NOT_FOUND = -32601;
export const JSONRPC_INVALID_PARAMS = -32602;
export const JSONRPC_INTERNAL_ERROR = -32603;

export class RpcError extends Error {
  readonly code: number;
  constructor(code: number, message: string) {
    super(message);
    this.code = code;
  }
}

export function parseParams<T>(schema: ZodType<T>, method: string, params: unknown): T {
  const parsed = schema.safeParse(params);
  if (!parsed.success) throw new RpcError(JSONRPC_INVALID_PARAMS, `invalid params for ${method}: ${parsed.error.message}`);
  return parsed.data;
}
