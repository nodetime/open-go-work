import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { resolvePosixShell } from "../src/exec/pty-manager.ts";

/** 终端 shell 解析:systemd 守护环境没有 $SHELL 时必须避开 dash(无 TAB 补全)。 */
describe("resolvePosixShell", () => {
  it("SHELL 显式配置且存在时优先", () => {
    assert.equal(resolvePosixShell({ SHELL: "/bin/zsh" }, (p) => p === "/bin/zsh"), "/bin/zsh");
  });

  it("SHELL 指向不存在的文件时忽略,探测 bash", () => {
    assert.equal(
      resolvePosixShell({ SHELL: "/gone/sh" }, (p) => p === "/bin/bash"),
      "/bin/bash",
    );
  });

  it("无 SHELL(守护进程常态):探测 bash,不落 dash", () => {
    assert.equal(resolvePosixShell({}, (p) => p === "/usr/bin/bash"), "/usr/bin/bash");
  });

  it("bash 也不存在(极简发行版):兜底 /bin/sh", () => {
    assert.equal(resolvePosixShell({}, () => false), "/bin/sh");
  });
});
