import { chmodSync, existsSync, mkdirSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { ENROLL_LABELS } from "@ogw/open-workd-protocol";
import { enrollNode, type EnrollDeps } from "../identity/enroll.ts";
import { KV_NAME, KV_NODE_ID, KV_SERVER_URL, removeIdentity } from "../identity/keys.ts";
import { ensureLayout, resolveHome, type NodeLayout } from "../paths.ts";
import { openDatabase } from "../store/db.ts";
import { getKv } from "../store/repos.ts";
import {
  SUPERVISOR_FLAG_VALUES,
  chooseSupervisor,
  createSystemSupervisorDeps,
  installSupervisor,
  type SupervisorDeps,
  type SupervisorKind,
} from "./supervisor.ts";

export const EXIT_OK = 0;
export const EXIT_FAILED = 1;
export const EXIT_BLOCKED = 2;
export const EXIT_ALREADY_ENROLLED = 3;
export const EXIT_ENROLL_FAILED = 5;
export const INSTALL_USAGE =
  "usage: open-workd install --server URL --name NAME --node-bin PATH [--label local|remote] [--work-dir PATH] [--supervisor auto|process|systemd-user|systemd-system] [--reinstall]\n" +
  "the enrollment token is read from the first line of stdin (never from argv)\n";
const DEFAULT_WORK_DIR = "~/workspace";

export interface InstallDeps extends EnrollDeps {
  readToken?: () => Promise<string>;
  /** The unpacked bundle this process runs from; `current` will point at it. */
  bundleDir?: string;
  /** Base for expanding a leading `~` in --work-dir. */
  homeDir?: string;
  supervisor?: SupervisorDeps;
}

type Label = (typeof ENROLL_LABELS)[number];
type SupervisorFlag = (typeof SUPERVISOR_FLAG_VALUES)[number];

const isLabel = (value: string): value is Label => (ENROLL_LABELS as readonly string[]).includes(value);
const isSupervisorFlag = (value: string): value is SupervisorFlag => (SUPERVISOR_FLAG_VALUES as readonly string[]).includes(value);

async function readFirstStdinLine(): Promise<string> {
  let text = "";
  for await (const chunk of process.stdin) {
    text += String(chunk);
    if (text.includes("\n")) break;
  }
  return text.split("\n")[0] ?? "";
}

// The control plane passes --work-dir through shlex.quote, so the shell never expands "~": do it here.
function expandHome(path: string, homeDir: string): string {
  if (path === "~") return homeDir;
  return path.startsWith("~/") ? join(homeDir, path.slice(2)) : path;
}

/** This file is <bundle>/src/install/command.ts: three levels up is the bundle (package) root. */
export function defaultBundleDir(): string {
  return dirname(dirname(dirname(fileURLToPath(import.meta.url))));
}

const quoteForSh = (value: string): string => `"${value.replace(/[\\$"`]/g, "\\$&")}"`;

/** Keeps every OGW-* line on one physical line and keeps the token out of them even if a server echoes it. */
function oneLine(text: string, token: string): string {
  return text.split(token).join("***").replace(/\s*\n\s*/g, " | ").trim();
}

interface ExistingIdentity {
  nodeId: string;
  name: string;
  serverUrl: string;
}

function existingIdentity(layout: NodeLayout): ExistingIdentity | undefined {
  const db = openDatabase(layout.dbFile);
  try {
    const nodeId = getKv(db, KV_NODE_ID);
    if (nodeId === undefined) return undefined;
    return { nodeId, name: getKv(db, KV_NAME) ?? "", serverUrl: getKv(db, KV_SERVER_URL) ?? "" };
  } finally {
    db.close();
  }
}

const trimTrailingSlashes = (url: string): string => url.replace(/\/+$/, "");

/**
 * SSH 一断,sshd 会关掉输出管道,下一次 write 触发 EPIPE;没有 error 监听时这会让进程直接崩溃,
 * 注册成功之后的托管步骤就做不完了。安装器的输出只是给控制面看的进度,丢了不致命。
 * 返回还原函数(测试用)。
 */
export function guardOutputStreams(): () => void {
  const ignore = (): void => undefined;
  process.stdout.on("error", ignore);
  process.stderr.on("error", ignore);
  // 有的 sshd 配置在会话结束时还会发 SIGHUP;注册之后的步骤必须能走完
  process.on("SIGHUP", ignore);
  return () => {
    process.stdout.off("error", ignore);
    process.stderr.off("error", ignore);
    process.off("SIGHUP", ignore);
  };
}

function discardLocalIdentity(layout: NodeLayout): void {
  const db = openDatabase(layout.dbFile);
  try {
    removeIdentity(layout, db);
  } finally {
    db.close();
  }
  // 托管标记一并清掉:重装要重新走完托管步骤
  rmSync(layout.supervisorFile, { force: true });
}

function switchCurrentLink(layout: NodeLayout, bundleDir: string): void {
  const temporary = `${layout.currentLink}.tmp`;
  rmSync(temporary, { force: true });
  symlinkSync(bundleDir, temporary);
  // rename over an existing symlink is atomic: the service never sees a missing `current`.
  renameSync(temporary, layout.currentLink);
}

function writeWrapper(layout: NodeLayout, nodeBin: string): void {
  mkdirSync(layout.binDir, { recursive: true });
  const wrapper = join(layout.binDir, "open-workd");
  writeFileSync(wrapper, `#!/bin/sh\nexec ${quoteForSh(nodeBin)} ${quoteForSh(join(layout.currentLink, "src", "cli.ts"))} "$@"\n`);
  chmodSync(wrapper, 0o755);
}

export async function runInstallCommand(args: string[], deps: InstallDeps = {}): Promise<number> {
  const write = deps.write ?? ((text: string) => void process.stdout.write(text));
  const writeError = deps.writeError ?? ((text: string) => void process.stderr.write(text));
  const emit = (line: string): void => write(`${line}\n`);

  let values: { server?: string; name?: string; "node-bin"?: string; label?: string; "work-dir"?: string; supervisor?: string; reinstall?: boolean };
  try {
    ({ values } = parseArgs({
      args,
      options: { server: { type: "string" }, name: { type: "string" }, "node-bin": { type: "string" }, label: { type: "string" }, "work-dir": { type: "string" }, supervisor: { type: "string" }, reinstall: { type: "boolean" } },
      strict: true,
    }));
  } catch (error) {
    writeError(`${error instanceof Error ? error.message : String(error)}\n${INSTALL_USAGE}`);
    return EXIT_FAILED;
  }
  const { server, name, "node-bin": nodeBin, label, supervisor: supervisorFlag = "auto", reinstall = false } = values;
  if (!server || !name || !nodeBin) {
    writeError(`--server, --name and --node-bin are required\n${INSTALL_USAGE}`);
    return EXIT_FAILED;
  }
  if (label !== undefined && !isLabel(label)) {
    writeError(`--label must be one of: ${ENROLL_LABELS.join(", ")}\n${INSTALL_USAGE}`);
    return EXIT_FAILED;
  }
  if (!isSupervisorFlag(supervisorFlag)) {
    writeError(`--supervisor must be one of: ${SUPERVISOR_FLAG_VALUES.join(", ")}\n${INSTALL_USAGE}`);
    return EXIT_FAILED;
  }
  const token = (await (deps.readToken ?? readFirstStdinLine)()).trim();
  if (!token) {
    writeError(`the enrollment token must be the first line of stdin\n${INSTALL_USAGE}`);
    return EXIT_FAILED;
  }

  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);

  // 1. Already enrolled. Fully installed (supervisor recorded) or a different node/control plane:
  //    touch nothing, so a repeated click never disturbs a running node. Enrolled under this name
  //    against this control plane but never supervised (a later step failed): finish the job below
  //    without registering again, otherwise the user is stuck (name taken / already enrolled).
  if (reinstall && existingIdentity(layout)) {
    // 控制台已吊销旧节点:本机身份还在(节点离线时收不到自毁指令),清掉它才能用同名重新注册
    discardLocalIdentity(layout);
    emit("OGW-STEP enroll 重装:已清除本机旧身份");
  }
  const identity = existingIdentity(layout);
  if (identity) {
    const sameNode = identity.name === name && trimTrailingSlashes(identity.serverUrl) === trimTrailingSlashes(server);
    const complete = existsSync(layout.supervisorFile);
    if (!sameNode || complete) {
      const hint = sameNode ? "" : "; to enroll under another name or control plane, revoke the node in the console and run `open-workd reset --yes` on this machine first";
      emit(`OGW-ERROR already enrolled name=${identity.name} node_id=${identity.nodeId} server=${identity.serverUrl}${hint}`);
      return EXIT_ALREADY_ENROLLED;
    }
    emit(`OGW-STEP enroll 本机已注册为 ${name},补做常驻托管`);
    emit(`OGW-ENROLLED node_id=${identity.nodeId}`);
    return finishInstall(layout, { deps, emit, token, nodeBin, supervisorFlag, restart: reinstall });
  }

  // 2. Work dir: a fresh machine has no ~/workspace, and doctor treats a missing work dir as a hard failure.
  const workDir = expandHome(values["work-dir"] ?? DEFAULT_WORK_DIR, deps.homeDir ?? homedir());
  try {
    mkdirSync(workDir, { recursive: true });
  } catch (error) {
    emit(`OGW-ERROR cannot create work dir ${workDir}: ${error instanceof Error ? error.message : String(error)}`);
    return EXIT_FAILED;
  }

  // 3. Doctor + enroll run in-process; the token goes straight into the request and never touches argv.
  emit("OGW-STEP doctor 环境检查");
  const quiet = { probe: deps.probe, env: deps.env, fetchImpl: deps.fetchImpl, write: () => undefined, writeError: () => undefined };
  const result = await enrollNode({ server, token, name, workDir, label }, quiet);
  if (result.kind === "blocked") {
    for (const item of result.assessment.items.filter((entry) => entry.level === "hard" && !entry.ok)) {
      emit(`[FAIL] ${item.id}: ${oneLine(item.detail, token)}${item.fix ? ` (fix: ${oneLine(item.fix, token)})` : ""}`);
    }
    emit(`OGW-ASSESSMENT ${JSON.stringify(result.assessment)}`);
    return EXIT_BLOCKED;
  }
  if (result.kind !== "enrolled") {
    emit(`OGW-ERROR ${oneLine(result.message, token)}`);
    return EXIT_ENROLL_FAILED;
  }
  emit(`OGW-STEP enroll 已注册为 ${name}`);
  emit(`OGW-ENROLLED node_id=${result.nodeId}`);
  return finishInstall(layout, { deps, emit, token, nodeBin, supervisorFlag, restart: reinstall });
}

interface FinishContext {
  deps: InstallDeps;
  emit: (line: string) => void;
  token: string;
  nodeBin: string;
  supervisorFlag: SupervisorFlag;
  restart: boolean;
}

/** From here the node is registered: any failure leaves it enrolled but not supervised, which a re-run repairs. */
async function finishInstall(layout: NodeLayout, context: FinishContext): Promise<number> {
  const { deps, emit, token, nodeBin, supervisorFlag, restart } = context;
  // 4. From here the node is registered: any failure leaves it enrolled but not supervised, so say so precisely.
  try {
    switchCurrentLink(layout, deps.bundleDir ?? defaultBundleDir());
    writeWrapper(layout, nodeBin);
    emit("OGW-STEP supervise 安装常驻托管");
    const supervisorDeps = deps.supervisor ?? createSystemSupervisorDeps();
    const kind: SupervisorKind = supervisorFlag === "auto" ? await chooseSupervisor(supervisorDeps.env) : supervisorFlag;
    const pathEnv = [dirname(nodeBin), (deps.env ?? process.env).PATH].filter(Boolean).join(":");
    const installed = await installSupervisor(kind, { nodeBin, cliPath: join(layout.currentLink, "src", "cli.ts"), home: layout.home, pathEnv }, supervisorDeps, { restart });
    writeFileSync(layout.supervisorFile, `${installed.kind}\n`);
    if (installed.warning) emit(`[WARN] ${installed.warning}`);
    rmSync(layout.incomingDir, { recursive: true, force: true });
  } catch (error) {
    emit(`OGW-ERROR ${oneLine(error instanceof Error ? error.message : String(error), token)}`);
    return EXIT_FAILED;
  }
  emit("OGW-STEP done 完成");
  return EXIT_OK;
}

