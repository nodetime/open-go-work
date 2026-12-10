import { chmodSync, existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createHash, createPrivateKey, createPublicKey, generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import { join } from "node:path";
import type { DatabaseSync } from "node:sqlite";
import { z } from "zod";
import { authPayload } from "@ogw/open-workd-protocol";
import type { NodeLayout } from "../paths.ts";
import { deleteKv, getKv, setKv, updateKvAtomically } from "../store/repos.ts";

export const KEY_FILE_NAME = "ed25519.key";
const KEY_FILE_MODE = 0o600;
const ED25519_RAW_KEY_BYTES = 32;

export const KV_NODE_ID = "node_id";
export const KV_SERVER_URL = "server_url";
export const KV_NAME = "name";
export const KV_PUBLIC_KEY = "public_key";
export const KV_WS_PATH = "ws_path";
/** An enrollment whose outcome is not known yet: key on disk, request sent or about to be sent. */
export const KV_PENDING_ENROLL = "pending_enroll";
const IDENTITY_KV_KEYS = [KV_NODE_ID, KV_SERVER_URL, KV_NAME, KV_PUBLIC_KEY, KV_WS_PATH, KV_PENDING_ENROLL] as const;

// Never holds the token itself, only its sha256: a retry with the same token proves a 409/422 means "not committed",
// while a retry with a different token says nothing about whether the first request was committed.
const PendingEnrollmentSchema = z.object({ server_url: z.string(), name: z.string(), public_key: z.string(), token_sha256: z.string() });
export type PendingEnrollment = z.infer<typeof PendingEnrollmentSchema>;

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
  return { privateKey, publicKeyBase64: rawPublicKeyBase64(publicKey) };
}

function rawPublicKeyBase64(publicKey: KeyObject): string {
  // SPKI DER for ed25519 is a fixed prefix followed by the 32 raw key bytes.
  const spki = publicKey.export({ format: "der", type: "spki" });
  return spki.subarray(spki.length - ED25519_RAW_KEY_BYTES).toString("base64");
}

/** Reloads the key a pending enrollment was started with, so a retry presents the same identity. */
export function readKeyPair(layout: NodeLayout): GeneratedKeyPair {
  const privateKey = createPrivateKey(readFileSync(keyFilePath(layout)));
  return { privateKey, publicKeyBase64: rawPublicKeyBase64(createPublicKey(privateKey)) };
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

const FINGERPRINT_HEX_CHARS = 16;

export function tokenSha256(token: string): string {
  return createHash("sha256").update(token).digest("hex");
}

/** Short display form of a public key, for comparing against the node list without printing the whole key. */
export function publicKeyFingerprint(publicKeyBase64: string): string {
  const digest = createHash("sha256").update(Buffer.from(publicKeyBase64, "base64")).digest("hex");
  return `sha256:${digest.slice(0, FINGERPRINT_HEX_CHARS)}`;
}

export function getPendingEnrollment(db: DatabaseSync): PendingEnrollment | undefined {
  const raw = getKv(db, KV_PENDING_ENROLL);
  if (raw === undefined) return undefined;
  try {
    return PendingEnrollmentSchema.parse(JSON.parse(raw));
  } catch (error) {
    throw new Error(`corrupt ${KV_PENDING_ENROLL} in node DB; run \`open-workd reset --yes\``, { cause: error });
  }
}

export function savePendingEnrollment(db: DatabaseSync, pending: PendingEnrollment): void {
  setKv(db, KV_PENDING_ENROLL, JSON.stringify(pending));
}

export function clearPendingEnrollment(db: DatabaseSync): void {
  deleteKv(db, [KV_PENDING_ENROLL]);
}

/** Identity rows and the pending marker change in one transaction: a crash leaves either pending or enrolled, never both or neither. */
export function saveEnrollment(
  db: DatabaseSync,
  enrollment: { nodeId: number; serverUrl: string; name: string; publicKeyBase64: string; wsPath: string },
): void {
  updateKvAtomically(
    db,
    {
      [KV_NODE_ID]: String(enrollment.nodeId),
      [KV_SERVER_URL]: enrollment.serverUrl,
      [KV_NAME]: enrollment.name,
      [KV_PUBLIC_KEY]: enrollment.publicKeyBase64,
      [KV_WS_PATH]: enrollment.wsPath,
    },
    [KV_PENDING_ENROLL],
  );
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
  deleteKv(db, IDENTITY_KV_KEYS);
}

export function signAuth(privateKey: KeyObject, nonce: string, nodeId: number, ts: number): string {
  return sign(null, Buffer.from(authPayload(nonce, nodeId, ts)), privateKey).toString("base64");
}

export function publicKeyFromBase64(publicKeyBase64: string): KeyObject {
  const raw = Buffer.from(publicKeyBase64, "base64");
  const spkiPrefix = Buffer.from("302a300506032b6570032100", "hex");
  return createPublicKey({ key: Buffer.concat([spkiPrefix, raw]), format: "der", type: "spki" });
}
