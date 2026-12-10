import { parseArgs } from "node:util";
import { resolve } from "node:path";
import { ENROLL_LABELS, EnrollResponseSchema, type Assessment } from "@ogw/open-workd-protocol";
import { runDoctor } from "../doctor/run.ts";
import { createSystemProbe, type Probe } from "../doctor/probe.ts";
import { ensureLayout, resolveHome } from "../paths.ts";
import { openDatabase } from "../store/db.ts";
import { getKv, saveAssessment } from "../store/repos.ts";
import type { NodeLayout } from "../paths.ts";
import type { DatabaseSync } from "node:sqlite";
import { mergeConfig } from "../link/node-config.ts";
import { serverEndpoint } from "../link/server-url.ts";
import {
  clearPendingEnrollment,
  generateKeyPair,
  getPendingEnrollment,
  keyFilePath,
  KV_NODE_ID,
  readKeyPair,
  saveEnrollment,
  savePendingEnrollment,
  tokenSha256,
  writePrivateKey,
  type GeneratedKeyPair,
  type PendingEnrollment,
} from "./keys.ts";
import { existsSync, rmSync } from "node:fs";

export const EXIT_OK = 0;
export const EXIT_USAGE = 1;
export const EXIT_BLOCKED = 2;
export const EXIT_ENROLL_FAILED = 3;
export const ENROLL_USAGE = "usage: open-workd enroll --server URL --token TOKEN --name NAME [--work-dir PATH] [--label local|remote]\n";
const ENROLL_PATH = "/api/open-workd/enroll";
const ENROLL_TIMEOUT_MS = 15_000;
const HTTP_OK = 200;
const HTTP_UNAUTHORIZED = 401;
// Statuses where the control plane refused this request. Committed nothing for THIS token; whether an earlier,
// lost request committed is only ruled out when it used the same token (the server checks the token first).
const EXPLICIT_REJECTIONS: ReadonlySet<number> = new Set([HTTP_UNAUTHORIZED, 409, 422]);
const KEPT_FOR_RETRY = "the node key and pending enrollment are kept; re-run `open-workd enroll` with the same --server and --name to retry with the same identity";

export interface EnrollDeps {
  probe?: Probe;
  env?: NodeJS.ProcessEnv;
  fetchImpl?: typeof fetch;
  write?: (text: string) => void;
  writeError?: (text: string) => void;
}

function describeBlockers(assessment: Assessment): string {
  return assessment.items
    .filter((item) => item.level === "hard" && !item.ok)
    .map((item) => `  [FAIL] ${item.id}: ${item.detail}${item.fix ? `\n         fix: ${item.fix}` : ""}`)
    .join("\n");
}

function describeRejection(status: number, body: unknown): string {
  const detail = typeof body === "object" && body !== null && "detail" in body ? JSON.stringify((body as { detail: unknown }).detail) : "";
  if (status === 401) return "token invalid, already used or expired; generate a new one in the console";
  if (status === 409) return `node name already taken${detail ? `: ${detail}` : ""}`;
  if (status === 422) return `control plane refused the assessment${detail ? `: ${detail}` : ""}`;
  return `unexpected response HTTP ${status}${detail ? `: ${detail}` : ""}`;
}

type EnrollLabel = (typeof ENROLL_LABELS)[number];

function isEnrollLabel(value: string): value is EnrollLabel {
  return (ENROLL_LABELS as readonly string[]).includes(value);
}

type EnrollOutcome =
  | { kind: "accepted"; nodeId: number; wsPath: string }
  | { kind: "rejected"; status: number; message: string }
  // The server may or may not have committed the node (and consumed the token).
  | { kind: "unknown"; message: string };

interface EnrollRequestInput {
  serverUrl: string;
  token: string;
  name: string;
  publicKeyBase64: string;
  assessment: Assessment;
  label?: EnrollLabel;
  fetchImpl: typeof fetch;
}

async function sendEnrollRequest(input: EnrollRequestInput): Promise<EnrollOutcome> {
  let response: Response;
  try {
    response = await input.fetchImpl(serverEndpoint(input.serverUrl, ENROLL_PATH), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ token: input.token, name: input.name, public_key: input.publicKeyBase64, assessment: input.assessment, ...(input.label ? { label: input.label } : {}) }),
      signal: AbortSignal.timeout(ENROLL_TIMEOUT_MS),
    });
  } catch (error) {
    return { kind: "unknown", message: `cannot reach control plane: ${error instanceof Error ? error.message : String(error)}` };
  }
  const body: unknown = await response.json().catch(() => undefined);
  if (EXPLICIT_REJECTIONS.has(response.status)) {
    return { kind: "rejected", status: response.status, message: describeRejection(response.status, body) };
  }
  const parsed = response.status === HTTP_OK ? EnrollResponseSchema.safeParse(body) : undefined;
  if (!parsed?.success) return { kind: "unknown", message: describeRejection(response.status, body) };
  return { kind: "accepted", nodeId: parsed.data.node_id, wsPath: parsed.data.ws_path };
}

/** Where this run starts from: a clean machine, a retry of an unresolved enrollment, or a refusal. */
type StartPoint = { kind: "fresh" } | { kind: "resume"; pending: PendingEnrollment } | { kind: "refuse"; message: string };

function startPoint(layout: NodeLayout, db: DatabaseSync, serverUrl: string, name: string): StartPoint {
  if (getKv(db, KV_NODE_ID) !== undefined) {
    return { kind: "refuse", message: "this machine already has a node identity; run `open-workd reset --yes` first" };
  }
  const pending = getPendingEnrollment(db);
  const keyExists = existsSync(keyFilePath(layout));
  if (!pending) {
    if (keyExists) return { kind: "refuse", message: "this machine already has a node identity; run `open-workd reset --yes` first" };
    return { kind: "fresh" };
  }
  if (!keyExists) {
    // The marker is written before the key and the request goes out only after both: nothing was ever sent.
    clearPendingEnrollment(db);
    return { kind: "fresh" };
  }
  if (pending.server_url !== serverUrl || pending.name !== name) {
    return {
      kind: "refuse",
      message:
        `an unresolved enrollment for name "${pending.name}" at ${pending.server_url} exists; re-run with that --server and --name to retry it, ` +
        "or ask an admin to check the node list before discarding it with `open-workd reset --yes`",
    };
  }
  return { kind: "resume", pending };
}

/** Fresh: marker first, then the key, so a crash in between leaves a marker without key, which the next run discards. */
function createPendingKey(layout: NodeLayout, db: DatabaseSync, pending: Omit<PendingEnrollment, "public_key">): GeneratedKeyPair {
  const pair = generateKeyPair();
  savePendingEnrollment(db, { ...pending, public_key: pair.publicKeyBase64 });
  try {
    writePrivateKey(layout, pair.privateKey);
  } catch (error) {
    clearPendingEnrollment(db);
    throw error;
  }
  return pair;
}

function discardPendingKey(layout: NodeLayout, db: DatabaseSync): void {
  // Key before marker: a crash in between leaves a marker without key, which the next run discards.
  rmSync(keyFilePath(layout), { force: true });
  clearPendingEnrollment(db);
}

/** Everything the enroll flow needs, minus argv parsing: shared by `open-workd enroll` and `open-workd install`. */
export interface EnrollInput {
  server: string;
  token: string;
  name: string;
  workDir?: string;
  label?: EnrollLabel;
}

export type EnrollResult =
  | { kind: "enrolled"; nodeId: number; assessment: Assessment }
  | { kind: "blocked"; assessment: Assessment }
  // The machine already has (or is mid-way through) a different identity; nothing was sent.
  | { kind: "refused"; message: string }
  | { kind: "failed"; message: string };

const EXIT_CODE_BY_RESULT: Record<EnrollResult["kind"], number> = {
  enrolled: EXIT_OK,
  blocked: EXIT_BLOCKED,
  refused: EXIT_USAGE,
  failed: EXIT_ENROLL_FAILED,
};

export async function runEnrollCommand(args: string[], deps: EnrollDeps = {}): Promise<number> {
  const writeError = deps.writeError ?? ((text: string) => void process.stderr.write(text));
  let values: { server?: string; token?: string; name?: string; "work-dir"?: string; label?: string };
  try {
    ({ values } = parseArgs({
      args,
      options: { server: { type: "string" }, token: { type: "string" }, name: { type: "string" }, "work-dir": { type: "string" }, label: { type: "string" } },
      strict: true,
    }));
  } catch (error) {
    writeError(`${error instanceof Error ? error.message : String(error)}\n${ENROLL_USAGE}`);
    return EXIT_USAGE;
  }
  const { server, token, name } = values;
  if (!server || !token || !name) {
    writeError(`--server, --token and --name are required\n${ENROLL_USAGE}`);
    return EXIT_USAGE;
  }
  const label = values.label;
  if (label !== undefined && !isEnrollLabel(label)) {
    writeError(`--label must be one of: ${ENROLL_LABELS.join(", ")}\n${ENROLL_USAGE}`);
    return EXIT_USAGE;
  }
  const result = await enrollNode({ server, token, name, workDir: values["work-dir"], label }, deps);
  return EXIT_CODE_BY_RESULT[result.kind];
}

/** Human-readable reasons still go through deps.write/writeError exactly as before; the result carries them too. */
export async function enrollNode(input: EnrollInput, deps: EnrollDeps = {}): Promise<EnrollResult> {
  const write = deps.write ?? ((text: string) => void process.stdout.write(text));
  const writeError = deps.writeError ?? ((text: string) => void process.stderr.write(text));
  const { token, name, label } = input;
  const serverUrl = input.server.replace(/\/+$/, "");
  const failed = (message: string): EnrollResult => {
    writeError(message.endsWith("\n") ? message : `${message}\n`);
    return { kind: "failed", message: message.trimEnd() };
  };

  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  try {
    const start = startPoint(layout, db, serverUrl, name);
    if (start.kind === "refuse") {
      writeError(`${start.message}\n`);
      return { kind: "refused", message: start.message };
    }

    // Persisted below so later node.assess runs check the same directory regardless of the daemon's cwd.
    const workDir = resolve(input.workDir ?? process.cwd());
    const assessment = await runDoctor({
      probe: deps.probe ?? createSystemProbe(),
      workDir,
      server: serverUrl,
      fetchImpl: deps.fetchImpl,
      env: deps.env,
    });
    saveAssessment(db, assessment.verdict, assessment.items);
    if (assessment.verdict === "blocked") {
      writeError(`this machine cannot be taken over:\n${describeBlockers(assessment)}\n`);
      return { kind: "blocked", assessment };
    }

    // Local config before the request: once the server accepts, nothing local may fail and strand the node.
    try {
      mergeConfig(layout, { work_dir: workDir });
    } catch (error) {
      return failed(`enroll failed: cannot write local config: ${error instanceof Error ? error.message : String(error)}`);
    }

    const resumed = start.kind === "resume";
    const tokenHash = tokenSha256(token);
    const pair = resumed ? readKeyPair(layout) : createPendingKey(layout, db, { server_url: serverUrl, name, token_sha256: tokenHash });
    if (resumed && pair.publicKeyBase64 !== start.pending.public_key) {
      // Sending a different key than the lost request did would register a second identity under one name.
      return failed("enroll failed: the key file does not match the pending enrollment; ask an admin to check the node list, then `open-workd reset --yes`");
    }
    const outcome = await sendEnrollRequest({
      serverUrl,
      token,
      name,
      publicKeyBase64: pair.publicKeyBase64,
      assessment,
      label,
      fetchImpl: deps.fetchImpl ?? fetch,
    });

    if (outcome.kind === "accepted") {
      try {
        saveEnrollment(db, { nodeId: outcome.nodeId, serverUrl, name, publicKeyBase64: pair.publicKeyBase64, wsPath: outcome.wsPath });
      } catch (error) {
        // The server committed this key: deleting it would orphan the node, so keep everything for an admin to resolve.
        return failed(
          `enroll failed: control plane accepted node_id=${outcome.nodeId} but saving it locally failed: ` +
            `${error instanceof Error ? error.message : String(error)}\n${KEPT_FOR_RETRY}`,
        );
      }
      write(`enrolled: node_id=${outcome.nodeId} name=${name} verdict=${assessment.verdict}\n`);
      return { kind: "enrolled", nodeId: outcome.nodeId, assessment };
    }

    if (outcome.kind === "unknown") {
      return failed(`enroll outcome unknown: ${outcome.message}\n${KEPT_FOR_RETRY}`);
    }

    // Only a same-token 409/422 proves the earlier attempt committed nothing. A 401, or any refusal of a new token,
    // leaves open that our own lost request registered this key, so it must survive.
    if (resumed && (outcome.status === HTTP_UNAUTHORIZED || tokenHash !== start.pending.token_sha256)) {
      return failed(
        `enroll failed: ${outcome.message}\n` +
          "an earlier attempt from this machine may already have been accepted, so the node key and pending enrollment are kept.\n" +
          `ask an admin to check the node list for "${name}": if it is absent, issue a new token and re-run enroll with it; ` +
          "if it is present, the admin decides whether to keep it (do not reset this machine) or revoke it, then issue a new token and retry",
      );
    }

    discardPendingKey(layout, db);
    return failed(`enroll failed: ${outcome.message}`);
  } finally {
    db.close();
  }
}
