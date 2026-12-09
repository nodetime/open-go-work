import { verify } from "node:crypto";
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { randomBytes } from "node:crypto";
import { WebSocketServer, type WebSocket } from "ws";
import { authPayload } from "@ogw/open-workd-protocol";
import { publicKeyFromBase64 } from "../src/identity/keys.ts";

export interface EnrollBehavior {
  status: number;
  body: unknown;
}

export interface Frame {
  [key: string]: unknown;
}

/** Test double for the control plane: HTTP enroll endpoint plus a WebSocket endpoint with the real handshake shape. */
export class FakeControlPlane {
  enrollRequests: { body: Frame }[] = [];
  enrollBehavior: EnrollBehavior = { status: 200, body: { node_id: 7, ws_path: "/api/open-workd/ws" } };
  /** "ready" completes the handshake; "reject" sends Rejected and closes 1008. */
  handshakeMode: "ready" | "reject" = "ready";
  /** Public key the handshake signature is verified against (taken from the enroll request). */
  publicKeyBase64 = "";
  /** When set, node.hello is answered with this error and the socket closes 1008 (like a version mismatch). */
  helloError: { code: number; message: string } | undefined;
  /** When true, node.hello is recorded but never answered (a server stuck after the handshake). */
  helloSilent = false;
  authResults: boolean[] = [];
  authFrames: Frame[] = [];
  connections: WebSocket[] = [];
  received: Frame[] = [];
  connectionCount = 0;
  private readonly http: Server;
  private readonly wss: WebSocketServer;
  private waiters: { predicate: (frame: Frame) => boolean; resolve: (frame: Frame) => void }[] = [];

  constructor() {
    this.http = createServer((request, response) => void this.onHttp(request, response));
    this.wss = new WebSocketServer({ server: this.http, path: "/api/open-workd/ws" });
    this.wss.on("connection", (socket) => this.onSocket(socket));
  }

  async start(): Promise<string> {
    await new Promise<void>((resolve) => this.http.listen(0, "127.0.0.1", resolve));
    return `http://127.0.0.1:${(this.http.address() as AddressInfo).port}`;
  }

  async stop(): Promise<void> {
    for (const client of this.wss.clients) client.terminate();
    this.wss.close();
    await new Promise<void>((resolve) => this.http.close(() => resolve()));
  }

  /** Resolves with the first frame (already received or future) matching the predicate. */
  waitFor(predicate: (frame: Frame) => boolean, timeoutMs = 3000): Promise<Frame> {
    const existing = this.received.find(predicate);
    if (existing) return Promise.resolve(existing);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("timed out waiting for frame")), timeoutMs);
      this.waiters.push({
        predicate,
        resolve: (frame) => {
          clearTimeout(timer);
          resolve(frame);
        },
      });
    });
  }

  latest(): WebSocket {
    return this.connections.at(-1)!;
  }

  sendRequest(id: string, method: string, params: Frame = {}): void {
    this.latest().send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
  }

  private async onHttp(request: IncomingMessage, response: import("node:http").ServerResponse): Promise<void> {
    const chunks: Buffer[] = [];
    for await (const chunk of request) chunks.push(chunk as Buffer);
    if (request.method === "POST" && request.url === "/api/open-workd/enroll") {
      const body = JSON.parse(Buffer.concat(chunks).toString()) as Frame;
      this.enrollRequests.push({ body });
      this.publicKeyBase64 = String(body.public_key);
      response.writeHead(this.enrollBehavior.status, { "content-type": "application/json" });
      response.end(JSON.stringify(this.enrollBehavior.body));
      return;
    }
    response.writeHead(200, { date: new Date().toUTCString() });
    response.end("ok");
  }

  private onSocket(socket: WebSocket): void {
    this.connectionCount += 1;
    this.connections.push(socket);
    const nonce = randomBytes(32).toString("base64");
    socket.send(JSON.stringify({ type: "challenge", nonce, server_time: Date.now() }));
    let authenticated = false;
    socket.on("message", (raw) => {
      const frame = JSON.parse(raw.toString()) as Frame;
      if (!authenticated) {
        this.authFrames.push(frame);
        const valid =
          frame.nonce === nonce &&
          verify(
            null,
            Buffer.from(authPayload(nonce, Number(frame.node_id), Number(frame.ts))),
            publicKeyFromBase64(this.publicKeyBase64),
            Buffer.from(String(frame.signature), "base64"),
          );
        this.authResults.push(valid);
        if (this.handshakeMode === "reject" || !valid) {
          socket.send(JSON.stringify({ type: "rejected", code: -32001, message: "unauthenticated" }));
          socket.close(1008);
          return;
        }
        authenticated = true;
        socket.send(JSON.stringify({ type: "ready", node_id: frame.node_id }));
        return;
      }
      if (frame.method === "node.hello" && typeof frame.id === "string" && this.helloError) {
        socket.send(JSON.stringify({ jsonrpc: "2.0", id: frame.id, error: this.helloError }));
        socket.close(1008);
        return;
      }
      if (frame.method === "node.hello" && typeof frame.id === "string" && !this.helloSilent) {
        socket.send(JSON.stringify({ jsonrpc: "2.0", id: frame.id, result: { accepted: true, server_time: Date.now() } }));
      }
      this.received.push(frame);
      for (const waiter of this.waiters.filter((entry) => entry.predicate(frame))) waiter.resolve(frame);
      this.waiters = this.waiters.filter((entry) => !entry.predicate(frame));
    });
  }
}
