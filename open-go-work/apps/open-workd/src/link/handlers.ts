import type { DatabaseSync } from "node:sqlite";
import type { z } from "zod";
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
import type { ExecHost } from "../exec/host.ts";
import { mergeConfig, type NodeConfig } from "./node-config.ts";
import { JSONRPC_INVALID_PARAMS, JSONRPC_METHOD_NOT_FOUND, parseParams, RpcError } from "./rpc-error.ts";

export { JSONRPC_INTERNAL_ERROR, JSONRPC_INVALID_PARAMS, JSONRPC_INVALID_REQUEST, JSONRPC_METHOD_NOT_FOUND, RpcError } from "./rpc-error.ts";

export type SessionOutput = z.infer<typeof SessionOutputParamsSchema>;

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
  /** Node-side execution (sessions, fs, pty, git); absent in tests that only exercise governance. */
  exec?: ExecHost;
  assess(): Promise<Assessment>;
  /** Resolves once the frame has been handed to the socket, which gives replay natural backpressure. */
  sendOutput(params: SessionOutput): Promise<void>;
}

type Handler = (context: HandlerContext, params: unknown) => Promise<HandlerOutcome>;

const OK = { ok: true } as const;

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
  if (!handler && context.exec?.handles(method)) return { result: await context.exec.request(method, params) };
  if (!handler) throw new RpcError(JSONRPC_METHOD_NOT_FOUND, `method not found: ${method}`);
  return handler(context, params);
}
