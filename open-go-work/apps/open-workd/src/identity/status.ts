import { parseArgs } from "node:util";
import { KV_CLAUDE_DETECTED } from "../exec/claude-install.ts";
import { ensureLayout, resolveHome } from "../paths.ts";
import { openDatabase } from "../store/db.ts";
import { getKv, latestAssessment, listChannelCursors } from "../store/repos.ts";
import { getPendingEnrollment, identityExists, KV_NAME, KV_NODE_ID, KV_SERVER_URL, publicKeyFingerprint, removeIdentity, type PendingEnrollment } from "./keys.ts";

export const EXIT_OK = 0;
export const EXIT_USAGE = 1;
export const EXIT_NOT_ENROLLED = 1;
export const RESET_USAGE = "usage: open-workd reset --yes\n";
export const STATUS_USAGE = "usage: open-workd status\n";

export interface SimpleCommandDeps {
  env?: NodeJS.ProcessEnv;
  write?: (text: string) => void;
  writeError?: (text: string) => void;
}

function io(deps: SimpleCommandDeps): { write: (t: string) => void; writeError: (t: string) => void } {
  return {
    write: deps.write ?? ((text) => void process.stdout.write(text)),
    writeError: deps.writeError ?? ((text) => void process.stderr.write(text)),
  };
}

export function runStatusCommand(args: string[], deps: SimpleCommandDeps = {}): number {
  const { write, writeError } = io(deps);
  try {
    parseArgs({ args, options: {}, strict: true });
  } catch (error) {
    writeError(`${error instanceof Error ? error.message : String(error)}\n${STATUS_USAGE}`);
    return EXIT_USAGE;
  }
  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  try {
    const nodeId = getKv(db, KV_NODE_ID);
    if (nodeId === undefined) {
      const pending = getPendingEnrollment(db);
      if (pending) {
        write(`${describePending(pending)}\nre-run \`open-workd enroll\` with the same --server and --name to finish it\n`);
        return EXIT_NOT_ENROLLED;
      }
      writeError("not enrolled; run `open-workd enroll` first\n");
      return EXIT_NOT_ENROLLED;
    }
    const assessment = latestAssessment(db);
    const lines = [
      `node_id: ${nodeId}`,
      `name: ${getKv(db, KV_NAME) ?? ""}`,
      `server: ${getKv(db, KV_SERVER_URL) ?? ""}`,
      `assessment: ${assessment ? `${assessment.verdict} (${assessment.checkedAt})` : "none"}`,
    ];
    lines.push(`claude: ${describeClaude(getKv(db, KV_CLAUDE_DETECTED))}`);
    const cursors = listChannelCursors(db);
    lines.push(cursors.length === 0 ? "channels: none" : "channels:");
    for (const cursor of cursors) lines.push(`  ${cursor.channel}: max_seq=${cursor.maxSeq} acked_seq=${cursor.ackedSeq}`);
    write(`${lines.join("\n")}\n`);
    return EXIT_OK;
  } finally {
    db.close();
  }
}

export function runResetCommand(args: string[], deps: SimpleCommandDeps = {}): number {
  const { write, writeError } = io(deps);
  let confirmed: boolean | undefined;
  try {
    ({ values: { yes: confirmed } } = parseArgs({ args, options: { yes: { type: "boolean" } }, strict: true }));
  } catch (error) {
    writeError(`${error instanceof Error ? error.message : String(error)}\n${RESET_USAGE}`);
    return EXIT_USAGE;
  }
  if (!confirmed) {
    writeError(`reset deletes this node's identity and cannot be undone; pass --yes to confirm\n${RESET_USAGE}`);
    return EXIT_USAGE;
  }
  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  try {
    const existed = identityExists(layout, db);
    const pending = getPendingEnrollment(db);
    removeIdentity(layout, db);
    write(existed ? "identity removed\n" : "no identity found; nothing to remove\n");
    if (pending) {
      // The control plane may have registered this key before the reply was lost; that node is now orphaned.
      write(
        `${describePending(pending)} was discarded; the control plane may already have registered it, ` +
          "so ask an admin to check the node list and revoke it if present\n",
      );
    }
    return EXIT_OK;
  } finally {
    db.close();
  }
}

function describePending(pending: PendingEnrollment): string {
  return `pending enrollment: server=${pending.server_url} name=${pending.name} public_key=${publicKeyFingerprint(pending.public_key)}`;
}

/** 节点库里记的 CC 探测结果(没有记录、记录损坏都说没探测过,不替它猜)。 */
export function describeClaude(raw: string | undefined): string {
  if (!raw) return "not detected";
  try {
    const d = JSON.parse(raw) as { found?: boolean; bin?: string | null; version?: string | null; install_kind?: string };
    if (!d.found || !d.bin) return "not installed";
    return `${d.bin} (${d.version ?? "?"}, ${d.install_kind})`;
  } catch {
    return "not detected";
  }
}
