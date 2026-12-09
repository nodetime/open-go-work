import { chmodSync, existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createPrivateKey, createPublicKey, generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import { join } from "node:path";
import type { DatabaseSync } from "node:sqlite";
import { authPayload } from "@ogw/open-workd-protocol";
import type { NodeLayout } from "../paths.ts";
import { getKv, setKv } from "../store/repos.ts";

export const KEY_FILE_NAME = "ed25519.key";
const KEY_FILE_MODE = 0o600;
const ED25519_RAW_KEY_BYTES = 32;

export const KV_NODE_ID = "node_id";
export const KV_SERVER_URL = "server_url";
export const KV_NAME = "name";
export const KV_PUBLIC_KEY = "public_key";
export const KV_WS_PATH = "ws_path";
const IDENTITY_KV_KEYS = [KV_NODE_ID, KV_SERVER_URL, KV_NAME, KV_PUBLIC_KEY, KV_WS_PATH] as const;

export interface GeneratedKeyPair {
  privateKey: KeyObject;
  /** Raw 32-byte ed25519 public key, standard base64 (the protocol's public_key format). */
  publicKeyBase64: string;
}

export interface NodeIdentity {
  nodeId: number;
  serverUrl: string;
  name: string;
  wsPath: string;
  privateKey: KeyObject;
}

export function keyFilePath(layout: NodeLayout): string {
  return join(layout.identityDir, KEY_FILE_NAME);
}

export function generateKeyPair(): GeneratedKeyPair {
  const { privateKey, publicKey } = generateKeyPairSync("ed25519");
  // SPKI DER for ed25519 is a fixed prefix followed by the 32 raw key bytes.
  const spki = publicKey.export({ format: "der", type: "spki" });
  return { privateKey, publicKeyBase64: spki.subarray(spki.length - ED25519_RAW_KEY_BYTES).toString("base64") };
}

export function identityExists(layout: NodeLayout, db: DatabaseSync): boolean {
  return existsSync(keyFilePath(layout)) || getKv(db, KV_NODE_ID) !== undefined;
}

/** The private key lives only in this 0600 file; it must never be written to the DB or logs. */
export function writePrivateKey(layout: NodeLayout, privateKey: KeyObject): void {
  const path = keyFilePath(layout);
  // "wx": never overwrite an existing key; mode on create avoids a window with wider permissions.
  writeFileSync(path, privateKey.export({ format: "pem", type: "pkcs8" }), { mode: KEY_FILE_MODE, flag: "wx" });
  chmodSync(path, KEY_FILE_MODE);
}

export function saveEnrollment(
  db: DatabaseSync,
  enrollment: { nodeId: number; serverUrl: string; name: string; publicKeyBase64: string; wsPath: string },
): void {
  setKv(db, KV_NODE_ID, String(enrollment.nodeId));
  setKv(db, KV_SERVER_URL, enrollment.serverUrl);
  setKv(db, KV_NAME, enrollment.name);
  setKv(db, KV_PUBLIC_KEY, enrollment.publicKeyBase64);
  setKv(db, KV_WS_PATH, enrollment.wsPath);
}

export function loadIdentity(layout: NodeLayout, db: DatabaseSync): NodeIdentity | undefined {
  const nodeId = getKv(db, KV_NODE_ID);
  const serverUrl = getKv(db, KV_SERVER_URL);
  if (nodeId === undefined || serverUrl === undefined) return undefined;
  const path = keyFilePath(layout);
  if (!existsSync(path)) throw new Error(`identity key file missing: ${path}`);
  return {
    nodeId: Number(nodeId),
    serverUrl,
    name: getKv(db, KV_NAME) ?? "",
    wsPath: getKv(db, KV_WS_PATH) ?? "",
    privateKey: createPrivateKey(readFileSync(path)),
  };
}

export function removeIdentity(layout: NodeLayout, db: DatabaseSync): void {
  rmSync(keyFilePath(layout), { force: true });
  const placeholders = IDENTITY_KV_KEYS.map(() => "?").join(",");
  db.prepare(`DELETE FROM kv WHERE key IN (${placeholders})`).run(...IDENTITY_KV_KEYS);
}

export function signAuth(privateKey: KeyObject, nonce: string, nodeId: number, ts: number): string {
  return sign(null, Buffer.from(authPayload(nonce, nodeId, ts)), privateKey).toString("base64");
}

export function publicKeyFromBase64(publicKeyBase64: string): KeyObject {
  const raw = Buffer.from(publicKeyBase64, "base64");
  const spkiPrefix = Buffer.from("302a300506032b6570032100", "hex");
  return createPublicKey({ key: Buffer.concat([spkiPrefix, raw]), format: "der", type: "spki" });
}
