import assert from "node:assert/strict";
import { existsSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import type { AddressInfo, Socket } from "node:net";
import { join } from "node:path";
import { test } from "node:test";
import { ERROR_CODES, GIT_ALLOWED_SUBCOMMANDS } from "@ogw/open-workd-protocol";
import { rejectGitArgs } from "../src/exec/git-run.ts";
import { JSONRPC_INTERNAL_ERROR, JSONRPC_INVALID_PARAMS, RpcError } from "../src/link/rpc-error.ts";
import { withExecRig, type ExecRig } from "./exec-rig.ts";

interface GitResult {
  code: number;
  stdout: string;
  stderr: string;
}

async function git(rig: ExecRig, args: string[], cwd = rig.work, timeoutMs?: number): Promise<GitResult> {
  return (await rig.host.request("git.run", { cwd, args, timeout_ms: timeoutMs })) as GitResult;
}

async function initRepo(rig: ExecRig): Promise<void> {
  await git(rig, ["init"]);
  await git(rig, ["add", "-A"]);
}

const invalidParams = (error: unknown): boolean => error instanceof RpcError && error.code === JSONRPC_INVALID_PARAMS;

test("should list exactly the subcommands the control plane GitOps runs when reading the allow list", () => {
  assert.deepEqual([...GIT_ALLOWED_SUBCOMMANDS].sort(), [
    "add", "branch", "checkout", "clean", "commit", "diff", "fetch", "init", "log", "ls-remote", "pull", "push", "remote", "rev-parse", "status",
  ]);
});

test("should accept a gitops-shaped argument list when every part is allowed", () => {
  assert.equal(rejectGitArgs(["push", "-u", "origin", "HEAD"]), undefined);
  assert.equal(rejectGitArgs(["status", "--porcelain=v1", "-b"]), undefined);
  assert.equal(rejectGitArgs(["commit", "-m", "feat: x"]), undefined);
  assert.equal(rejectGitArgs(["checkout", "HEAD", "--", "a.txt"]), undefined);
});

test("should reject a subcommand outside the allow list when git.run is called", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(git(rig, ["config", "core.sshCommand", "evil"]), invalidParams);
    await assert.rejects(git(rig, ["clone", "https://example.com/x.git"]), invalidParams);
    await assert.rejects(git(rig, ["stash"]), invalidParams);
  });
});

test("should reject an empty argument list when git.run is called", () => {
  assert.match(String(rejectGitArgs([])), /needs a subcommand/);
});

test("should reject a leading global option when it replaces the subcommand", () => {
  assert.ok(rejectGitArgs(["-c", "core.sshCommand=evil", "status"]));
  assert.ok(rejectGitArgs(["-C", "/", "status"]));
  assert.ok(rejectGitArgs(["--exec-path=/tmp", "status"]));
});

test("should reject -c anywhere in the arguments when git.run is called", () => {
  assert.ok(rejectGitArgs(["status", "-c", "core.hooksPath=/tmp/h"]));
  assert.ok(rejectGitArgs(["fetch", "-ccore.sshCommand=evil", "origin"]));
});

test("should reject command-executing options when git.run is called", () => {
  for (const option of ["--upload-pack=evil", "--receive-pack=evil", "--exec=evil", "--config=core.x=y", "--output=/tmp/f"]) {
    assert.ok(rejectGitArgs(["fetch", option, "origin"]), option);
  }
});

test("should reject abbreviated command-executing options when git would accept the prefix", () => {
  assert.ok(rejectGitArgs(["fetch", "--upload", "origin"]));
  assert.ok(rejectGitArgs(["push", "--receive", "origin"]));
  assert.ok(rejectGitArgs(["ls-remote", "--exe=evil"]));
});

test("should reject -u when the subcommand is not push", () => {
  assert.ok(rejectGitArgs(["fetch", "-u", "origin"]));
  assert.ok(rejectGitArgs(["ls-remote", "-uevil", "origin"]));
});

test("should allow --cached and similar long options that merely start with -c", () => {
  assert.equal(rejectGitArgs(["diff", "--cached"]), undefined);
});

test("should not inspect pathspecs when they follow the option terminator", () => {
  assert.equal(rejectGitArgs(["checkout", "HEAD", "--", "-c", "--exec"]), undefined);
});

test("should reject git.run when an argument contains NUL", () => {
  assert.ok(rejectGitArgs(["log", "a\0b"]));
});

test("should run git init and status when cwd is inside the work dir", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "x");
    const init = await git(rig, ["init"]);
    assert.equal(init.code, 0);
    const status = await git(rig, ["status", "--porcelain=v1", "-b"]);
    assert.equal(status.code, 0);
    assert.match(status.stdout, /\?\? a\.txt/);
  });
});

test("should return the git exit code and stderr when the command fails", async () => {
  await withExecRig(async (rig) => {
    const result = await git(rig, ["status"]);
    assert.notEqual(result.code, 0);
    assert.match(result.stderr, /not a git repository/);
  });
});

test("should keep non-ASCII paths unescaped when git prints them", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "中文.txt"), "x");
    await git(rig, ["init"]);
    const status = await git(rig, ["status", "--porcelain=v1"]);
    assert.match(status.stdout, /中文\.txt/);
  });
});

test("should commit and log when the identity comes from the environment", async () => {
  const identity = { GIT_AUTHOR_NAME: "t", GIT_AUTHOR_EMAIL: "t@example.com", GIT_COMMITTER_NAME: "t", GIT_COMMITTER_EMAIL: "t@example.com" };
  Object.assign(process.env, identity);
  try {
    await withExecRig(async (rig) => {
      writeFileSync(join(rig.work, "a.txt"), "x");
      await initRepo(rig);
      const commit = await git(rig, ["commit", "-m", "feat: first"]);
      assert.equal(commit.code, 0);
      const log = await git(rig, ["log", "-1", "--oneline"]);
      assert.match(log.stdout, /feat: first/);
    });
  } finally {
    for (const key of Object.keys(identity)) delete process.env[key];
  }
});

test("should reject with -32002 when cwd is outside the work dirs", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(git(rig, ["status"], rig.outside), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds);
  });
});

test("should reject with -32002 when cwd is a symlink leading outside", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(rig.outside, join(rig.work, "link"));
    await assert.rejects(git(rig, ["status"], join(rig.work, "link")), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds);
  });
});

test("should reject cwd with invalid params when it is a file", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "f"), "x");
    await assert.rejects(git(rig, ["status"], join(rig.work, "f")), invalidParams);
  });
});

test("should not run anything when the ext transport is requested in a remote url", async () => {
  await withExecRig(async (rig) => {
    await git(rig, ["init"]);
    await git(rig, ["remote", "add", "origin", `ext::sh -c "touch ${join(rig.outside, "pwned")}"`]);
    const fetched = await git(rig, ["fetch", "origin"]);
    assert.notEqual(fetched.code, 0);
    assert.ok(!existsSync(join(rig.outside, "pwned")));
  });
});

test("should fail with an internal error when git exceeds the timeout", async () => {
  // A git:// peer that accepts and never answers keeps fetch blocked until the node's timer kills it.
  const sockets = new Set<Socket>();
  const server = createServer((socket) => sockets.add(socket));
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    await withExecRig(async (rig) => {
      await git(rig, ["init"]);
      await git(rig, ["remote", "add", "origin", `git://127.0.0.1:${(server.address() as AddressInfo).port}/r.git`]);
      await assert.rejects(
        git(rig, ["fetch", "origin"], rig.work, 300),
        (error: unknown) => error instanceof RpcError && error.code === JSONRPC_INTERNAL_ERROR && /timed out after 300ms/.test(error.message),
      );
    });
  } finally {
    for (const socket of sockets) socket.destroy();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});
