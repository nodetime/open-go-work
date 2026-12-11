import { randomUUID } from "node:crypto";
import { loadavg } from "node:os";
import type { DatabaseSync } from "node:sqlite";
import { WebSocket, type RawData } from "ws";
import {
  AuthSchema,
  ChallengeSchema,
  ERROR_CODES,
  ErrorResponseSchema,
  NodeHelloResultSchema,
  NotificationSchema,
  PROTOCOL_VERSION,
  ReadySchema,
  RejectedSchema,
  RequestSchema,
  StreamAckParamsSchema,
  SuccessResponseSchema,
  TIMING,
  type Assessment,
} from "@ogw/open-workd-protocol";
import type { NodeIdentity } from "../identity/keys.ts";
import { signAuth } from "../identity/keys.ts";
import type { NodeLayout } from "../paths.ts";
import type { StreamLog } from "../streams/stream-log.ts";
import type { TunnelProxy } from "../tunnel/proxy.ts";
import type { ExecHost } from "../exec/host.ts";
import { nodeCapabilities } from "../doctor/fake.ts";
import { getReceipt, putReceipt } from "../store/repos.ts";
import { sampleMemory } from "../telemetry/memory.ts";
import { backoffDelayMs, type BackoffOptions } from "./backoff.ts";
import {
  handleRequest,
  JSONRPC_INTERNAL_ERROR,
  JSONRPC_INVALID_REQUEST,
  RpcError,
  type HandlerContext,
  type HandlerOutcome,
  type TerminalAction,
} from "./handlers.ts";
import { DEFAULT_MAX_CONCURRENCY, effectiveWorkDirs, readConfig } from "./node-config.ts";
import { websocketEndpoint } from "./server-url.ts";

export const EXIT_OK = 0;
export const EXIT_FAILURE = 1;
export const EXIT_REJECTED = 3;
export const EXIT_REPLACED = 4;
export const EXIT_VERSION_INCOMPATIBLE = 5;

const MS_PER_SECOND = 1000;
const CLOSE_NORMAL = 1000;
// Server close code when a newer connection for the same node took over.
export const CLOSE_REPLACED = 4000;
const OPEN_WORKD_VERSION_FALLBACK = "0.0.0";
const RECEIPT_MAX_CHARS = 64 * 1024;
const STATE_RUNNING = "running";
const STATE_WAITING = "waiting";

export interface ControlLinkTiming {
  heartbeatIntervalMs: number;
  pingIntervalMs: number;
  handshakeTimeoutMs: number;
  backoff: BackoffOptions;
}

export const DEFAULT_TIMING: ControlLinkTiming = {
  heartbeatIntervalMs: TIMING.heartbeatIntervalSeconds * MS_PER_SECOND,
  pingIntervalMs: 20 * MS_PER_SECOND,
  handshakeTimeoutMs: TIMING.handshakeTimeoutSeconds * MS_PER_SECOND,
  backoff: {},
};

export interface ControlLinkOptions {
  identity: NodeIdentity;
  layout: NodeLayout;
  db: DatabaseSync;
  streams: StreamLog;
  /** Fresh assessment for node.assess and, when none is stored yet, node.hello. */
  assess: () => Promise<Assessment>;
  /** Most recent stored assessment; node.hello falls back to assess() when absent. */
  latestAssessment: () => Assessment | undefined;
  openWorkdVersion?: string;
  /** Loopback capability tunnel; attached to each established session and detached when it ends. */
  tunnel?: TunnelProxy;
  /** Sessions, fs, terminals and git; attached to each established session and detached when it ends. */
  exec?: ExecHost;
  timing?: Partial<ControlLinkTiming>;
  now?: () => number;
  /** Waits out a backoff delay; resolves early (without error) when the signal aborts. */
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  log?: (message: string) => void;
}

type SessionEnd =
  | { kind: "lost"; established: boolean }
  | { kind: "rejected" }
  | { kind: "replaced" }
  | { kind: "version_incompatible" }
  | { kind: "terminal"; action: TerminalAction }
  | { kind: "stopped" };

function defaultSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    const timer = setTimeout(done, ms);
    function done(): void {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    }
    signal.addEventListener("abort", done);
  });
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

class ConnectionClosedError extends Error {
  constructor() {
    super("connection closed before a response arrived");
  }
}

interface PendingResponse {
  resolve: (message: unknown) => void;
  reject: (error: Error) => void;
}

/** Heartbeat state: a node whose latest assessment is blocked cannot take work, so it reports waiting. */
function heartbeatState(assessment: Assessment | undefined): string {
  return assessment?.verdict === "blocked" ? STATE_WAITING : STATE_RUNNING;
}

class HelloRefusedError extends Error {
  readonly code: number;
  constructor(code: number, message: string) {
    super(message);
    this.code = code;
  }
}

export class ControlLink {
  private readonly options: ControlLinkOptions;
  private readonly timing: ControlLinkTiming;
  private readonly abort = new AbortController();
  private activeSocket: WebSocket | undefined;
  // Process-wide (not per session): a retry of the same id on a new connection must wait for the old handler.
  private readonly inflight = new Map<string, Promise<void>>();

  constructor(options: ControlLinkOptions) {
    this.options = options;
    this.timing = { ...DEFAULT_TIMING, ...options.timing };
  }

  /** Graceful shutdown (SIGINT/SIGTERM): closes the socket and makes run() resolve with 0. */
  stop(): void {
    this.abort.abort();
    this.activeSocket?.close(CLOSE_NORMAL);
  }

  /** Runs until a terminal outcome and returns the process exit code. Never rejects on network errors. */
  async run(): Promise<number> {
    const sleep = this.options.sleep ?? defaultSleep;
    let attempt = 0;
    while (!this.abort.signal.aborted) {
      const end = await this.runSession();
      switch (end.kind) {
        case "stopped":
          return EXIT_OK;
        case "rejected":
          this.log("control plane rejected this node; not reconnecting");
          return EXIT_REJECTED;
        case "replaced":
          this.log("connection replaced by a newer instance of this node; exiting without reconnect");
          return EXIT_REPLACED;
        case "version_incompatible":
          this.log("control plane refused this node's protocol version; upgrade open-workd. Not reconnecting");
          return EXIT_VERSION_INCOMPATIBLE;
        case "terminal":
          this.log(`governance ${end.action} completed; exiting`);
          return EXIT_OK;
        case "lost":
          // A session that got as far as hello proved the path works, so backoff starts over.
          if (end.established) attempt = 0;
          break;
      }
      const delayMs = backoffDelayMs(attempt, this.timing.backoff);
      attempt += 1;
      this.log(`disconnected; reconnecting in ${delayMs}ms`);
      await sleep(delayMs, this.abort.signal);
    }
    return EXIT_OK;
  }

  private log(message: string): void {
    this.options.log?.(message);
  }

  private runSession(): Promise<SessionEnd> {
    const { identity } = this.options;
    const url = websocketEndpoint(identity.serverUrl, identity.wsPath);
    const now = this.options.now ?? Date.now;
    return new Promise<SessionEnd>((resolve) => {
      const socket = new WebSocket(url, { handshakeTimeout: this.timing.handshakeTimeoutMs });
      this.activeSocket = socket;
      const timers: NodeJS.Timeout[] = [];
      const pendingResponses = new Map<string, PendingResponse>();
      let established = false;
      let ready = false;
      let awaitingPong = false;
      let override: SessionEnd | undefined;
      let finished = false;

      const send = (frame: unknown): Promise<void> =>
        new Promise((done, fail) => {
          if (socket.readyState !== WebSocket.OPEN) {
            fail(new Error("socket not open"));
            return;
          }
          socket.send(JSON.stringify(frame), (error) => (error ? fail(error) : done()));
        });
      const sendQuietly = (frame: unknown): void => {
        send(frame).catch((error: unknown) => this.log(`send failed: ${errorMessage(error)}`));
      };

      const finish = (end: SessionEnd): void => {
        if (finished) return;
        finished = true;
        for (const timer of timers) {
          clearInterval(timer);
          clearTimeout(timer);
        }
        this.activeSocket = undefined;
        this.options.tunnel?.detach();
        this.options.exec?.detach();
        // Nothing can answer on a closed socket; fail waiters now instead of leaking them forever.
        for (const pending of pendingResponses.values()) pending.reject(new ConnectionClosedError());
        pendingResponses.clear();
        resolve(end);
      };

      const handshakeTimer = setTimeout(() => {
        this.log("handshake timed out");
        socket.terminate();
      }, this.timing.handshakeTimeoutMs);
      timers.push(handshakeTimer);

      const handlerContext: HandlerContext = {
        db: this.options.db,
        layout: this.options.layout,
        streams: this.options.streams,
        exec: this.options.exec,
        assess: this.options.assess,
        sendOutput: (params) => send({ jsonrpc: "2.0", method: "session.output", params }),
      };

      const request = (method: string, params: unknown): Promise<unknown> =>
        new Promise((done, fail) => {
          const id = randomUUID();
          pendingResponses.set(id, { resolve: done, reject: fail });
          send({ jsonrpc: "2.0", id, method, params }).catch((error: unknown) => {
            pendingResponses.delete(id);
            fail(error);
          });
        });

      const sendHello = async (): Promise<void> => {
        const assessment = this.options.latestAssessment() ?? (await this.options.assess());
        // A server that finished the handshake but never answers hello would otherwise park the node forever.
        const helloTimer = setTimeout(() => {
          this.log("hello response timed out");
          socket.terminate();
        }, this.timing.handshakeTimeoutMs);
        timers.push(helloTimer);
        const workDirs = effectiveWorkDirs(readConfigSafely(this.options.layout, (message) => this.log(message)));
        const response = await request("node.hello", {
          protocol_version: PROTOCOL_VERSION,
          open_workd_version: this.options.openWorkdVersion ?? OPEN_WORKD_VERSION_FALLBACK,
          os: process.platform,
          arch: process.arch,
          node_runtime: process.versions.node,
          capabilities: nodeCapabilities(),
          session_inventory: this.options.exec?.sessions.inventory() ?? { running: [], pending_exit: [] },
          channels: this.options.streams.channels().map((channel) => ({ channel, max_seq: this.options.streams.maxSeq(channel) })),
          assessment,
          ...(workDirs.length > 0 ? { work_dirs: workDirs } : {}),
        });
        clearTimeout(helloTimer);
        const success = SuccessResponseSchema.safeParse(response);
        if (!success.success || !NodeHelloResultSchema.safeParse(success.data.result).success) {
          const parsedError = ErrorResponseSchema.safeParse(response);
          if (parsedError.success) {
            throw new HelloRefusedError(parsedError.data.error.code, `hello refused (${parsedError.data.error.code}): ${parsedError.data.error.message}`);
          }
          throw new Error("unexpected hello response");
        }
        established = true;
        this.options.tunnel?.attach({
          notify: (method, params) => sendQuietly({ jsonrpc: "2.0", method, params }),
          request: async (method, params) => {
            const reply = await request(method, params);
            const success = SuccessResponseSchema.safeParse(reply);
            if (success.success) return success.data.result;
            const failure = ErrorResponseSchema.safeParse(reply);
            throw new Error(failure.success ? `${method} refused (${failure.data.error.code})` : `unexpected ${method} response`);
          },
        });
        this.options.exec?.attach({ notify: (method, params) => send({ jsonrpc: "2.0", method, params }) });
        this.startHeartbeat(timers, sendQuietly, assessment);
      };

      const processRequest = async (id: string, method: string, params: unknown): Promise<void> => {
        const receipt = getReceipt(this.options.db, id);
        if (receipt && receipt.method !== method) {
          // Same id, different command: replaying the old result would silently skip this one.
          this.log(`request id reused for ${method} (recorded for ${receipt.method}); refusing`);
          sendQuietly({
            jsonrpc: "2.0",
            id,
            error: { code: JSONRPC_INVALID_REQUEST, message: `request id already used for a different method` },
          });
          return;
        }
        if (receipt) {
          // Idempotency: a replayed id returns the recorded outcome without re-executing the action.
          sendQuietly({ jsonrpc: "2.0", id, ...(JSON.parse(receipt.resultJson) as object) });
          return;
        }
        let outcome: HandlerOutcome | undefined;
        let payload: { result: unknown } | { error: { code: number; message: string } };
        try {
          outcome = await handleRequest(handlerContext, method, params);
          payload = { result: outcome.result };
        } catch (error) {
          if (!(error instanceof RpcError)) this.log(`handler ${method} failed: ${errorMessage(error)}`);
          payload =
            error instanceof RpcError
              ? { error: { code: error.code, message: error.message } }
              : { error: { code: JSONRPC_INTERNAL_ERROR, message: `internal error handling ${method}` } };
        }
        // Only final outcomes are recorded. An internal error (including a replay cut short by a disconnect)
        // is transient, so a retry of the same id must run again rather than get the failure back forever.
        // Large results (fs.read, git diff) are not recorded: a retry of that id simply runs again, and the
        // receipt table must not grow by megabytes per call.
        const resultJson = JSON.stringify(payload);
        const final = !("error" in payload) || payload.error.code !== JSONRPC_INTERNAL_ERROR;
        if (final && resultJson.length <= RECEIPT_MAX_CHARS) {
          putReceipt(this.options.db, { requestId: id, method, resultJson });
        }
        try {
          await send({ jsonrpc: "2.0", id, ...payload });
        } catch (error) {
          this.log(`reply to ${method} not delivered: ${errorMessage(error)}`);
        }
        if (outcome?.terminal) {
          override = { kind: "terminal", action: outcome.terminal };
          socket.close(CLOSE_NORMAL);
        }
      };

      const onNotification = (method: string, params: unknown): void => {
        if (method === "tunnel.chunk" || method === "tunnel.end") {
          if (method === "tunnel.chunk") this.options.tunnel?.handleChunk(params);
          else this.options.tunnel?.handleEnd(params);
          return;
        }
        if (this.options.exec?.handlesNotification(method)) {
          try {
            this.options.exec.notify(method, params);
          } catch (error) {
            this.log(`${method} dropped: ${errorMessage(error)}`);
          }
          return;
        }
        if (method !== "stream.ack") {
          this.log(`ignoring unknown notification ${method}`);
          return;
        }
        const parsed = StreamAckParamsSchema.safeParse(params);
        if (!parsed.success) {
          this.log("ignoring malformed stream.ack");
          return;
        }
        try {
          this.options.streams.ack(parsed.data.channel, parsed.data.seq);
        } catch (error) {
          this.log(`stream.ack ignored: ${errorMessage(error)}`);
        }
      };

      const onFrame = (raw: RawData): void => {
        let frame: unknown;
        try {
          frame = JSON.parse(raw.toString());
        } catch {
          this.log("dropping non-JSON frame");
          return;
        }
        if (!ready) {
          this.onHandshakeFrame(frame, socket, now, {
            onReady: () => {
              ready = true;
              clearTimeout(handshakeTimer);
              sendHello().catch((error: unknown) => {
                this.log(`hello failed: ${errorMessage(error)}`);
                // Reconnecting cannot fix a protocol mismatch; make it terminal.
                if (error instanceof HelloRefusedError && error.code === ERROR_CODES.versionIncompatible) {
                  override = { kind: "version_incompatible" };
                }
                socket.close(CLOSE_NORMAL);
              });
            },
            onRejected: () => {
              override = { kind: "rejected" };
            },
          });
          return;
        }
        const asRequest = RequestSchema.safeParse(frame);
        if (asRequest.success) {
          const { id, method, params } = asRequest.data;
          // A copy arriving while the first is still running waits for it, then is answered from the receipt.
          const work = (this.inflight.get(id) ?? Promise.resolve())
            .then(() => processRequest(id, method, params))
            .catch((error: unknown) => this.log(`request ${method} aborted: ${errorMessage(error)}`));
          this.inflight.set(id, work);
          void work.then(() => {
            if (this.inflight.get(id) === work) this.inflight.delete(id);
          });
          return;
        }
        const asNotification = NotificationSchema.safeParse(frame);
        if (asNotification.success) {
          onNotification(asNotification.data.method, asNotification.data.params);
          return;
        }
        const asResponse = SuccessResponseSchema.safeParse(frame);
        const asError = ErrorResponseSchema.safeParse(frame);
        const responseId = asResponse.success ? asResponse.data.id : asError.success ? asError.data.id : null;
        const waiter = responseId === null ? undefined : pendingResponses.get(responseId);
        if (waiter && responseId !== null) {
          pendingResponses.delete(responseId);
          waiter.resolve(frame);
          return;
        }
        this.log("dropping unrecognised frame");
      };

      socket.on("message", onFrame);
      socket.on("pong", () => {
        awaitingPong = false;
      });
      timers.push(
        setInterval(() => {
          if (socket.readyState !== WebSocket.OPEN) return;
          if (awaitingPong) {
            // No pong for a whole interval: the path is dead even if TCP has not noticed.
            this.log("ping timeout; terminating connection");
            socket.terminate();
            return;
          }
          awaitingPong = true;
          socket.ping();
        }, this.timing.pingIntervalMs),
      );
      socket.on("error", (error) => this.log(`socket error: ${error.message}`));
      socket.on("close", (code) => {
        if (override) {
          finish(override);
          return;
        }
        if (this.abort.signal.aborted) {
          finish({ kind: "stopped" });
          return;
        }
        finish(code === CLOSE_REPLACED ? { kind: "replaced" } : { kind: "lost", established });
      });
    });
  }

  private onHandshakeFrame(
    frame: unknown,
    socket: WebSocket,
    now: () => number,
    hooks: { onReady: () => void; onRejected: () => void },
  ): void {
    const { identity } = this.options;
    const challenge = ChallengeSchema.safeParse(frame);
    if (challenge.success) {
      const ts = now();
      const auth = {
        type: "auth" as const,
        node_id: identity.nodeId,
        nonce: challenge.data.nonce,
        ts,
        signature: signAuth(identity.privateKey, challenge.data.nonce, identity.nodeId, ts),
      };
      AuthSchema.parse(auth);
      socket.send(JSON.stringify(auth));
      return;
    }
    if (ReadySchema.safeParse(frame).success) {
      hooks.onReady();
      return;
    }
    const rejected = RejectedSchema.safeParse(frame);
    if (rejected.success) {
      this.log(`handshake rejected (${rejected.data.code}): ${rejected.data.message}`);
      hooks.onRejected();
      return;
    }
    this.log("unexpected frame during handshake; closing");
    socket.close(CLOSE_NORMAL);
  }

  private startHeartbeat(timers: NodeJS.Timeout[], sendQuietly: (frame: unknown) => void, helloAssessment: Assessment): void {
    const beat = (): void => {
      const config = readConfigSafely(this.options.layout, (message) => this.log(message));
      // Re-read every beat: node.assess stores a newer assessment that may flip the node in or out of waiting.
      const latest = this.options.latestAssessment() ?? helloAssessment;
      sendQuietly({
        jsonrpc: "2.0",
        method: "node.heartbeat",
        params: {
          state: heartbeatState(latest),
          active_channels: this.options.exec?.activeChannels() ?? 0,
          max_concurrency: config.max_concurrency ?? DEFAULT_MAX_CONCURRENCY,
          load: loadavg() as [number, number, number],
          memory: sampleMemory(),
        },
      });
    };
    beat();
    timers.push(setInterval(beat, this.timing.heartbeatIntervalMs));
  }
}

function readConfigSafely(layout: NodeLayout, log: (message: string) => void): ReturnType<typeof readConfig> {
  try {
    return readConfig(layout);
  } catch (error) {
    // A broken config must not silence heartbeats: the node would be declared stale for a local file problem.
    log(`heartbeat using defaults: ${errorMessage(error)}`);
    return {};
  }
}
