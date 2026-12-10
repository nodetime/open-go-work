import type { DatabaseSync } from "node:sqlite";
import type { z, ZodType } from "zod";
import {
  ERROR_CODES,
  GovConfigureParamsSchema,
  GovDisconnectParamsSchema,
  GovRevokeParamsSchema,
  NodeAssessParamsSchema,
  NodeAssessResultSchema,
  PacksManifestParamsSchema,
  PacksPutParamsSchema,
  StreamResumeParamsSchema,
  type Assessment,
  type SessionOutputParamsSchema,
} from "@ogw/open-workd-protocol";
import { removeIdentity } from "../identity/keys.ts";
import type { NodeLayout } from "../paths.ts";
import type { StreamLog } from "../streams/stream-log.ts";
import { appendAudit, saveAssessment } from "../store/repos.ts";
import { installPack, PackRejectedError, packsManifest } from "../packs/store.ts";
import { mergeConfig, type NodeConfig } from "./node-config.ts";

export const JSONRPC_INVALID_REQUEST = -32600;
export const JSONRPC_METHOD_NOT_FOUND = -32601;
export const JSONRPC_INVALID_PARAMS = -32602;
export const JSONRPC_INTERNAL_ERROR = -32603;

export type SessionOutput = z.infer<typeof SessionOutputParamsSchema>;

export class RpcError extends Error {
  readonly code: number;
  constructor(code: number, message: string) {
    super(message);
    this.code = code;
  }
}

/** "disconnect" and "revoke" end the daemon after the reply is flushed; neither is reconnected. */
export type TerminalAction = "disconnect" | "revoke";

export interface HandlerOutcome {
  result: unknown;
  terminal?: TerminalAction;
}

export interface HandlerContext {
  db: DatabaseSync;
  layout: NodeLayout;
  streams: StreamLog;
  assess(): Promise<Assessment>;
  /** Resolves once the frame has been handed to the socket, which gives replay natural backpressure. */
  sendOutput(params: SessionOutput): Promise<void>;
}

type Handler = (context: HandlerContext, params: unknown) => Promise<HandlerOutcome>;

const OK = { ok: true } as const;

function parseParams<T>(schema: ZodType<T>, method: string, params: unknown): T {
  const parsed = schema.safeParse(params);
  if (!parsed.success) throw new RpcError(JSONRPC_INVALID_PARAMS, `invalid params for ${method}: ${parsed.error.message}`);
  return parsed.data;
}

const HANDLERS = new Map<string, Handler>([
  [
    "node.assess",
    async (context, params) => {
      parseParams(NodeAssessParamsSchema, "node.assess", params);
      const assessment = await context.assess();
      saveAssessment(context.db, assessment.verdict, assessment.items);
      return { result: NodeAssessResultSchema.parse(assessment) };
    },
  ],
  [
    "gov.disconnect",
    async (context, params) => {
      const { reason } = parseParams(GovDisconnectParamsSchema, "gov.disconnect", params);
      appendAudit(context.db, "gov.disconnect", { reason: reason ?? null });
      return { result: OK, terminal: "disconnect" };
    },
  ],
  [
    "gov.revoke",
    async (context, params) => {
      parseParams(GovRevokeParamsSchema, "gov.revoke", params);
      appendAudit(context.db, "gov.revoke", {});
      removeIdentity(context.layout, context.db);
      return { result: OK, terminal: "revoke" };
    },
  ],
  [
    "gov.configure",
    async (context, params) => {
      const patch = parseParams(GovConfigureParamsSchema, "gov.configure", params);
      // Drop undefined keys so an omitted field never erases a previously configured value.
      const changes = Object.fromEntries(Object.entries(patch).filter(([, value]) => value !== undefined)) as NodeConfig;
      // work_dirs[0] is the primary work dir that doctor re-checks on node.assess.
      if (changes.work_dirs?.[0]) changes.work_dir = changes.work_dirs[0];
      mergeConfig(context.layout, changes);
      appendAudit(context.db, "gov.configure", changes);
      return { result: OK };
    },
  ],
  [
    "packs.manifest",
    async (context, params) => {
      parseParams(PacksManifestParamsSchema, "packs.manifest", params);
      return { result: { packs: packsManifest(context.layout) } };
    },
  ],
  [
    "packs.put",
    async (context, params) => {
      const put = parseParams(PacksPutParamsSchema, "packs.put", params);
      try {
        installPack(context.layout, put);
      } catch (error) {
        if (error instanceof PackRejectedError) throw new RpcError(JSONRPC_INVALID_PARAMS, error.message);
        throw error;
      }
      return { result: OK };
    },
  ],
  [
    "stream.resume",
    async (context, params) => {
      const { channel, after_seq: afterSeq } = parseParams(StreamResumeParamsSchema, "stream.resume", params);
      if (!context.streams.channels().includes(channel)) {
        throw new RpcError(ERROR_CODES.channelNotFound, `channel not found: ${channel}`);
      }
      let replayed = 0;
      for await (const record of context.streams.read(channel, afterSeq)) {
        await context.sendOutput({ channel, seq: record.seq, ts: record.ts, data: record.data });
        replayed += 1;
      }
      return { result: { replayed } };
    },
  ],
]);

export async function handleRequest(context: HandlerContext, method: string, params: unknown): Promise<HandlerOutcome> {
  const handler = HANDLERS.get(method);
  if (!handler) throw new RpcError(JSONRPC_METHOD_NOT_FOUND, `method not found: ${method}`);
  return handler(context, params);
}
