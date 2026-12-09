import { parseArgs } from "node:util";
import { resolve } from "node:path";
import { EnrollResponseSchema, type Assessment } from "@ogw/open-workd-protocol";
import { runDoctor } from "../doctor/run.ts";
import { createSystemProbe, type Probe } from "../doctor/probe.ts";
import { ensureLayout, resolveHome } from "../paths.ts";
import { openDatabase } from "../store/db.ts";
import { saveAssessment } from "../store/repos.ts";
import { mergeConfig } from "../link/node-config.ts";
import { serverEndpoint } from "../link/server-url.ts";
import { generateKeyPair, identityExists, keyFilePath, saveEnrollment, writePrivateKey } from "./keys.ts";
import { rmSync } from "node:fs";

export const EXIT_OK = 0;
export const EXIT_USAGE = 1;
export const EXIT_BLOCKED = 2;
export const EXIT_ENROLL_FAILED = 3;
export const ENROLL_USAGE = "usage: open-workd enroll --server URL --token TOKEN --name NAME [--work-dir PATH]\n";
const ENROLL_PATH = "/api/open-workd/enroll";
const ENROLL_TIMEOUT_MS = 15_000;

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

export async function runEnrollCommand(args: string[], deps: EnrollDeps = {}): Promise<number> {
  const write = deps.write ?? ((text: string) => void process.stdout.write(text));
  const writeError = deps.writeError ?? ((text: string) => void process.stderr.write(text));
  let values: { server?: string; token?: string; name?: string; "work-dir"?: string };
  try {
    ({ values } = parseArgs({
      args,
      options: { server: { type: "string" }, token: { type: "string" }, name: { type: "string" }, "work-dir": { type: "string" } },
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
  const serverUrl = server.replace(/\/+$/, "");

  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  try {
    if (identityExists(layout, db)) {
      writeError("this machine already has a node identity; run `open-workd reset --yes` first\n");
      return EXIT_USAGE;
    }

    // Persisted below so later node.assess runs check the same directory regardless of the daemon's cwd.
    const workDir = resolve(values["work-dir"] ?? process.cwd());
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
      return EXIT_BLOCKED;
    }

    const { privateKey, publicKeyBase64 } = generateKeyPair();
    // Key first: a successful enrollment must never exist without its key. Removed again on any failure.
    writePrivateKey(layout, privateKey);
    try {
      let response: Response;
      try {
        response = await (deps.fetchImpl ?? fetch)(serverEndpoint(serverUrl, ENROLL_PATH), {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ token, name, public_key: publicKeyBase64, assessment }),
          signal: AbortSignal.timeout(ENROLL_TIMEOUT_MS),
        });
      } catch (error) {
        throw new EnrollError(`cannot reach control plane: ${error instanceof Error ? error.message : String(error)}`);
      }
      const body: unknown = await response.json().catch(() => undefined);
      const parsed = response.status === 200 ? EnrollResponseSchema.safeParse(body) : undefined;
      if (!parsed?.success) throw new EnrollError(describeRejection(response.status, body));
      saveEnrollment(db, { nodeId: parsed.data.node_id, serverUrl, name, publicKeyBase64, wsPath: parsed.data.ws_path });
      mergeConfig(layout, { work_dir: workDir });
      write(`enrolled: node_id=${parsed.data.node_id} name=${name} verdict=${assessment.verdict}\n`);
      return EXIT_OK;
    } catch (error) {
      rmSync(keyFilePath(layout), { force: true });
      if (!(error instanceof EnrollError)) throw error;
      writeError(`enroll failed: ${error.message}\n`);
      return EXIT_ENROLL_FAILED;
    }
  } finally {
    db.close();
  }
}

class EnrollError extends Error {}
