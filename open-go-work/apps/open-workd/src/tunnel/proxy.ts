import { randomUUID } from "node:crypto";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import {
  TunnelChunkParamsSchema,
  TunnelEndParamsSchema,
  TunnelRequestResultSchema,
  type TUNNEL_TARGETS,
} from "@ogw/open-workd-protocol";
import { TUNNEL_LOOPBACK_HOST } from "./state.ts";

const MIB = 1024 * 1024;
export const TUNNEL_MAX_REQUEST_BYTES = 32 * MIB;
export const METHOD_TUNNEL_REQUEST = "tunnel.request";
export const METHOD_TUNNEL_CANCEL = "tunnel.cancel";
export const TUNNEL_LINK_LOST_ERROR = "control link lost";

const HTTP_FORBIDDEN = 403;
const HTTP_NOT_FOUND = 404;
const HTTP_PAYLOAD_TOO_LARGE = 413;
const HTTP_BAD_GATEWAY = 502;
const HTTP_UNAVAILABLE = 503;

type TunnelTarget = (typeof TUNNEL_TARGETS)[number];

// Path prefix on the loopback listener -> control-plane target; everything else is 404.
const ROUTES: readonly { prefix: string; target: TunnelTarget }[] = [
  { prefix: "/gateway/", target: "gateway" },
  { prefix: "/approvals/", target: "approvals" },
];

// Set by the HTTP layer itself (chunked re-framing) or connection-scoped; must not be copied across hops.
const REQUEST_HEADERS_DROPPED = new Set(["host", "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade", "expect"]);
const RESPONSE_HEADERS_DROPPED = new Set(["content-length", "transfer-encoding", "connection", "keep-alive"]);

/** The slice of the control link the proxy needs: one request/response call on the current connection. */
export interface TunnelTransport {
  request(method: string, params: unknown): Promise<unknown>;
  /** Fire-and-forget notification; failures are the transport's to log. */
  notify(method: string, params: unknown): void;
}

interface StreamState {
  queue: Buffer[];
  ended: boolean;
  clientGone: boolean;
  error: string | undefined;
  wake: (() => void) | undefined;
}

export interface TunnelProxyOptions {
  log?: (message: string) => void;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function resolveRoute(url: string): { target: TunnelTarget; path: string } | undefined {
  for (const { prefix, target } of ROUTES) {
    // Keep the leading slash of the upstream path: "/gateway/v1/x" -> "/v1/x".
    if (url.startsWith(prefix)) return { target, path: url.slice(prefix.length - 1) };
  }
  return undefined;
}

function sendJsonError(response: ServerResponse, status: number, message: string): void {
  if (response.headersSent) {
    response.destroy();
    return;
  }
  response.writeHead(status, { "content-type": "application/json" });
  response.end(JSON.stringify({ error: { type: "tunnel_error", message } }));
}

async function readBody(request: IncomingMessage): Promise<Buffer | undefined> {
  const parts: Buffer[] = [];
  let size = 0;
  for await (const part of request) {
    const buffer = part as Buffer;
    size += buffer.length;
    if (size > TUNNEL_MAX_REQUEST_BYTES) return undefined;
    parts.push(buffer);
  }
  return Buffer.concat(parts);
}

function forwardedHeaders(request: IncomingMessage): Record<string, string> {
  const headers: Record<string, string> = {};
  for (const [name, value] of Object.entries(request.headers)) {
    if (value === undefined || REQUEST_HEADERS_DROPPED.has(name)) continue;
    headers[name] = Array.isArray(value) ? value.join(", ") : value;
  }
  return headers;
}

/**
 * Loopback HTTP listener that carries whitelisted requests over the control link. It never holds
 * credentials: the control plane injects the real gateway key / bridge token. Bodies are never logged.
 */
export class TunnelProxy {
  private readonly log: (message: string) => void;
  private readonly server: Server;
  private readonly streams = new Map<string, StreamState>();
  private transport: TunnelTransport | undefined;

  constructor(options: TunnelProxyOptions = {}) {
    this.log = options.log ?? (() => undefined);
    this.server = createServer((request, response) => {
      this.handle(request, response).catch((error: unknown) => {
        this.log(`tunnel request failed: ${errorMessage(error)}`);
        sendJsonError(response, HTTP_BAD_GATEWAY, "tunnel internal error");
      });
    });
  }

  /** Listens on loopback only; port 0 picks a free one. Returns the bound port. */
  async start(port = 0): Promise<number> {
    await new Promise<void>((resolve, reject) => {
      this.server.once("error", reject);
      this.server.listen(port, TUNNEL_LOOPBACK_HOST, () => {
        this.server.off("error", reject);
        resolve();
      });
    });
    return (this.server.address() as AddressInfo).port;
  }

  async stop(): Promise<void> {
    this.detach();
    this.server.closeAllConnections();
    await new Promise<void>((resolve) => this.server.close(() => resolve()));
  }

  /** Called when a control-link session is ready to carry requests. */
  attach(transport: TunnelTransport): void {
    this.transport = transport;
  }

  /** Called when the link drops: in-flight responses end with an error instead of hanging. */
  detach(): void {
    this.transport = undefined;
    for (const state of this.streams.values()) this.finish(state, TUNNEL_LINK_LOST_ERROR);
  }

  handleChunk(params: unknown): void {
    const parsed = TunnelChunkParamsSchema.safeParse(params);
    if (!parsed.success) {
      this.log("ignoring malformed tunnel.chunk");
      return;
    }
    const state = this.streams.get(parsed.data.stream_id);
    if (!state) return;
    state.queue.push(Buffer.from(parsed.data.data_base64, "base64"));
    state.wake?.();
  }

  handleEnd(params: unknown): void {
    const parsed = TunnelEndParamsSchema.safeParse(params);
    if (!parsed.success) {
      this.log("ignoring malformed tunnel.end");
      return;
    }
    const state = this.streams.get(parsed.data.stream_id);
    if (state) this.finish(state, parsed.data.error);
  }

  private finish(state: StreamState, error?: string): void {
    state.ended = true;
    state.error ??= error;
    state.wake?.();
  }

  // Browsers on this machine can reach loopback too; the control plane injects real credentials, so a web
  // page must not be able to drive the tunnel (cross-origin POST, DNS rebinding). CC sends none of these.
  private isBrowserOrForeign(request: IncomingMessage): boolean {
    if (request.headers.origin !== undefined) return true;
    const fetchSite = request.headers["sec-fetch-site"];
    if (fetchSite !== undefined && fetchSite !== "none") return true;
    const port = (this.server.address() as AddressInfo | null)?.port;
    const host = request.headers.host;
    return host !== `127.0.0.1:${port}` && host !== `localhost:${port}`;
  }

  private async handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
    if (this.isBrowserOrForeign(request)) {
      sendJsonError(response, HTTP_FORBIDDEN, "forbidden");
      return;
    }
    const route = resolveRoute(request.url ?? "");
    if (!route) {
      sendJsonError(response, HTTP_NOT_FOUND, "not found");
      return;
    }
    const body = await readBody(request);
    if (!body) {
      sendJsonError(response, HTTP_PAYLOAD_TOO_LARGE, "request body too large");
      return;
    }
    const transport = this.transport;
    if (!transport) {
      sendJsonError(response, HTTP_UNAVAILABLE, "control link is not connected");
      return;
    }
    const streamId = randomUUID();
    const state: StreamState = { queue: [], ended: false, clientGone: false, error: undefined, wake: undefined };
    // Registered before the request goes out: chunks may arrive in the same tick as the response frame.
    this.streams.set(streamId, state);
    response.once("close", () => {
      state.clientGone = true;
      state.wake?.();
      // Client aborted (e.g. a CC turn was interrupted) before the stream finished: tell the control plane
      // to stop the upstream request, otherwise it keeps generating tokens and holds a stream slot.
      if (!state.ended) transport.notify(METHOD_TUNNEL_CANCEL, { stream_id: streamId });
    });
    try {
      let result: ReturnType<typeof TunnelRequestResultSchema.safeParse>;
      try {
        const raw = await transport.request(METHOD_TUNNEL_REQUEST, {
          stream_id: streamId,
          target: route.target,
          method: request.method ?? "GET",
          path: route.path,
          headers: forwardedHeaders(request),
          body_base64: body.toString("base64"),
        });
        result = TunnelRequestResultSchema.safeParse(raw);
      } catch (error) {
        this.log(`tunnel ${route.target} request failed: ${errorMessage(error)}`);
        sendJsonError(response, HTTP_BAD_GATEWAY, "control plane unavailable");
        return;
      }
      if (!result.success) {
        sendJsonError(response, HTTP_BAD_GATEWAY, "malformed control plane response");
        return;
      }
      if (state.clientGone) return;
      await this.relay(response, state, result.data);
    } finally {
      this.streams.delete(streamId);
    }
  }

  private async relay(response: ServerResponse, state: StreamState, head: { status: number; headers: Record<string, string> }): Promise<void> {
    const headers = Object.fromEntries(Object.entries(head.headers).filter(([name]) => !RESPONSE_HEADERS_DROPPED.has(name.toLowerCase())));
    response.writeHead(head.status, headers);
    for (;;) {
      const chunk = state.queue.shift();
      if (chunk) {
        // Awaiting drain before the next shift is the node-side backpressure point.
        if (!response.write(chunk)) await this.drained(response, () => state.clientGone);
        continue;
      }
      if (state.clientGone) return;
      if (state.ended) break;
      await new Promise<void>((resolve) => {
        state.wake = resolve;
      });
      state.wake = undefined;
    }
    if (state.error) {
      this.log(`tunnel stream ended with error: ${state.error}`);
      // Abort rather than end(): a clean end would make a truncated SSE body look complete.
      response.destroy(new Error(state.error));
      return;
    }
    response.end();
  }

  private drained(response: ServerResponse, gone: () => boolean): Promise<void> {
    return new Promise((resolve) => {
      if (gone()) {
        resolve();
        return;
      }
      response.once("drain", resolve);
      response.once("close", resolve);
    });
  }
}
