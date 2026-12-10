import assert from "node:assert/strict";
import { symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { ERROR_CODES } from "@ogw/open-workd-protocol";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../src/link/rpc-error.ts";
import { withExecRig, type ExecRig, type SinkFrame } from "./exec-rig.ts";

const b64 = (text: string): string => Buffer.from(text).toString("base64");
const isExit = (ptyId: string) => (frame: SinkFrame) => frame.method === "pty.exit" && frame.params.pty_id === ptyId;

function outputOf(rig: ExecRig, ptyId: string): string {
  return rig.frames
    .filter((frame) => frame.method === "pty.output" && frame.params.pty_id === ptyId)
    .map((frame) => Buffer.from(String(frame.params.data_base64), "base64").toString("utf8"))
    .join("");
}

async function waitForOutput(rig: ExecRig, ptyId: string, needle: string): Promise<void> {
  const deadline = Date.now() + 5000;
  while (!outputOf(rig, ptyId).includes(needle)) {
    if (Date.now() > deadline) throw new Error(`pty output never contained ${needle}`);
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
}

const open = (rig: ExecRig, ptyId = "t1", cwd = rig.work): Promise<unknown> => rig.host.request("pty.open", { pty_id: ptyId, cwd, cols: 80, rows: 24 });

test("should echo typed input back as base64 pty.output when a terminal is open", async () => {
  await withExecRig(async (rig) => {
    assert.deepEqual(await open(rig), { ok: true });
    rig.host.notify("pty.input", { pty_id: "t1", data_base64: b64("echo pty-$((20+22))\n") });
    await waitForOutput(rig, "t1", "pty-42");
  });
});

test("should start the shell in the requested cwd when the terminal opens", async () => {
  await withExecRig(async (rig) => {
    await open(rig);
    rig.host.notify("pty.input", { pty_id: "t1", data_base64: b64("pwd\n") });
    await waitForOutput(rig, "t1", rig.work);
  });
});

test("should send pty.exit with the shell exit code when the shell exits", async () => {
  await withExecRig(async (rig) => {
    await open(rig);
    rig.host.notify("pty.input", { pty_id: "t1", data_base64: b64("exit 3\n") });
    const exit = await rig.waitForFrame(isExit("t1"));
    assert.equal(exit.params.code, 3);
  });
});

test("should apply the new size when pty.resize is sent", async () => {
  await withExecRig(async (rig) => {
    await open(rig);
    rig.host.notify("pty.resize", { pty_id: "t1", cols: 100, rows: 40 });
    rig.host.notify("pty.input", { pty_id: "t1", data_base64: b64("stty size\n") });
    await waitForOutput(rig, "t1", "40 100");
  });
});

test("should close the shell and report exit when pty.close is called", async () => {
  await withExecRig(async (rig) => {
    await open(rig);
    assert.deepEqual(await rig.host.request("pty.close", { pty_id: "t1" }), { ok: true });
    await rig.waitForFrame(isExit("t1"));
  });
});

test("should reject pty.close with -32004 when the terminal is unknown", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(
      rig.host.request("pty.close", { pty_id: "nope" }),
      (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.channelNotFound,
    );
  });
});

test("should reject a second open with -32003 when the pty id is in use", async () => {
  await withExecRig(async (rig) => {
    await open(rig);
    await assert.rejects(open(rig), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.concurrencyFull);
  });
});

test("should reject pty.open with -32002 when cwd is outside the work dirs", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(open(rig, "t1", rig.outside), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds);
  });
});

test("should reject pty.open with -32002 when cwd is a symlink leading outside", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(rig.outside, join(rig.work, "link"));
    await assert.rejects(open(rig, "t1", join(rig.work, "link")), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds);
  });
});

test("should reject pty.open with invalid params when cwd is a file", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "f"), "x");
    await assert.rejects(open(rig, "t1", join(rig.work, "f")), (error: unknown) => error instanceof RpcError && error.code === JSONRPC_INVALID_PARAMS);
  });
});

test("should close an idle terminal when no traffic arrives within the idle timeout", async () => {
  await withExecRig(
    async (rig) => {
      await open(rig);
      await rig.waitForFrame(isExit("t1"));
    },
    {},
    300,
  );
});

test("should keep a terminal open when input keeps arriving within the idle timeout", async () => {
  await withExecRig(
    async (rig) => {
      await open(rig);
      for (let round = 0; round < 6; round += 1) {
        rig.host.notify("pty.input", { pty_id: "t1", data_base64: b64(" \n") });
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
      assert.equal(rig.frames.filter(isExit("t1")).length, 0);
    },
    {},
    500,
  );
});

test("should close all terminals when the link detaches", async () => {
  await withExecRig(async (rig) => {
    await open(rig);
    rig.host.detach();
    await new Promise((resolve) => setTimeout(resolve, 500));
    assert.equal(rig.host.ptys.openCount(), 0);
  });
});
