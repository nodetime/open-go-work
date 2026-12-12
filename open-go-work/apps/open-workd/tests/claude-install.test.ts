import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { classifyInstall, ClaudeInstaller, resolveClaudeBin, type ProcessStep } from "../src/exec/claude-install.ts";
import type { NodeConfig } from "../src/link/node-config.ts";
import type { NodeLayout } from "../src/paths.ts";

/** Claude Code 的查找/安装/升级:与启动会话同一规则解析,按安装方式原地处理。
 *  全部用临时目录与假执行器,不碰机器上真实的 npm / claude。 */

const exec = (path: string) => writeFileSync(path, "#!/bin/sh\n", { mode: 0o755 });

interface Harness {
  home: string;
  layout: NodeLayout;
  /** 守护进程 node 所在目录(装 CC 用的 npm 在它旁边) */
  nodeBin: string;
  /** 守护进程的 PATH:测试在构造 installer 之前调整 */
  pathDirs: string[];
  config: NodeConfig;
  /** 落盘的 claude_command */
  savedCommands: string[];
  steps: ProcessStep[];
  /** 假装的已装版本;null = --version 失败 */
  version: string | null;
  exitCode: number;
  output: string;
  onInstall: (step: ProcessStep) => Promise<void> | void;
  /** 安装步骤要产出的行数(测日志上限) */
  emit: number;
}

function harness(t: { after: (fn: () => void) => void }, managedNode: boolean): Harness {
  const home = mkdtempSync(join(tmpdir(), "ogw-claude-"));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  // managedNode=true:守护进程跑在平台 node 上(~/.open-workd/node);false:跑在机器上另装的 node 上
  const nodeBin = join(home, managedNode ? "node" : "own-node", "bin");
  const pathDir = join(home, "on-path");
  for (const dir of [nodeBin, pathDir]) mkdirSync(dir, { recursive: true });
  exec(join(nodeBin, "node"));
  mkdirSync(join(nodeBin, "..", "lib", "node_modules", "npm", "bin"), { recursive: true });
  writeFileSync(join(nodeBin, "..", "lib", "node_modules", "npm", "bin", "npm-cli.js"), "");
  return {
    home,
    layout: { home, configFile: join(home, "config.json") } as NodeLayout,
    nodeBin,
    pathDirs: [nodeBin, pathDir],
    config: {},
    savedCommands: [],
    steps: [],
    version: "2.1.341",
    exitCode: 0,
    output: "",
    onInstall: () => {},
    emit: 0,
  };
}

function installer(h: Harness): ClaudeInstaller {
  return new ClaudeInstaller({
    layout: h.layout,
    config: () => h.config,
    setClaudeCommand: (command) => {
      h.savedCommands.push(command);
      h.config = { ...h.config, claude_command: command };
    },
    execPath: join(h.nodeBin, "node"),
    env: { PATH: h.pathDirs.join(":") },
    now: () => 1797100000000,
    run: async (step, onLine) => {
      h.steps.push(step);
      if (step.label === "claude --version") {
        return h.version === null ? { code: 1, output: "boom" } : { code: 0, output: `${h.version} (Claude Code)\n` };
      }
      for (const line of h.output.split("\n")) if (line) onLine(line);
      if (step.label.startsWith("npm install")) {
        for (let i = 1; i <= h.emit; i += 1) onLine(`line ${i}`);
        await h.onInstall(step);
        if (h.exitCode === 0) h.version = "2.1.346";
      }
      if (step.label === "claude update" && h.exitCode === 0) h.version = "2.1.400";
      return { code: h.exitCode, output: h.output };
    },
  });
}

async function settled(node: ClaudeInstaller) {
  for (let i = 0; i < 400; i += 1) {
    const info = await node.inspect();
    if (info.job?.state !== "running") return info;
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.fail("upgrade job did not settle");
}

/** 放一个假的 npm 全局安装(bin 链接到 <prefix>/lib/node_modules 下的包),并让它排到 PATH 最前——
 *  即「节点上原本就装了 claude,会话启动的会是它」。 */
function fakeGlobalInstall(h: Harness, prefix: string): string {
  const pkg = join(prefix, "lib", "node_modules", "@anthropic-ai", "claude-code");
  mkdirSync(pkg, { recursive: true });
  exec(join(pkg, "cli.js")); // 真实入口文件带可执行位:isExecutableFile 顺着链接看目标
  mkdirSync(join(prefix, "bin"), { recursive: true });
  symlinkSync(join(pkg, "cli.js"), join(prefix, "bin", "claude"));
  h.pathDirs.unshift(join(prefix, "bin"));
  return join(prefix, "bin", "claude");
}

test("resolveClaudeBin: 配置写了路径就只认它,否则按 PATH 顺序找第一个可执行文件", (t) => {
  const h = harness(t, true);
  const claude = join(h.pathDirs[1], "claude");
  assert.equal(resolveClaudeBin(claude, { PATH: "" }), null, "不存在的显式路径");
  exec(claude);
  assert.equal(resolveClaudeBin(claude, { PATH: "" }), claude, "显式路径不查 PATH");
  mkdirSync(join(h.nodeBin, "claude")); // 排在前的同名目录不算可执行文件
  assert.equal(resolveClaudeBin("claude", { PATH: h.pathDirs.join(":") }), claude);
  assert.equal(resolveClaudeBin("claude", { PATH: "/nonexistent" }), null);
});

test("classifyInstall: 平台目录 / npm 全局 / 原生安装器 / 认不出", (t) => {
  const h = harness(t, true);
  assert.deepEqual(classifyInstall(join(h.home, "node", "lib", "node_modules", "@anthropic-ai", "claude-code", "cli.js"), h.home), {
    install_kind: "managed",
    prefix: join(h.home, "node"),
  });
  assert.deepEqual(classifyInstall("/opt/nvm/versions/node/v24.1.0/lib/node_modules/@anthropic-ai/claude-code/cli.js", h.home), {
    install_kind: "npm_global",
    prefix: "/opt/nvm/versions/node/v24.1.0",
  });
  assert.deepEqual(classifyInstall("/opt/npm-global/node_modules/@anthropic-ai/claude-code/cli.js", h.home), {
    install_kind: "npm_global",
    prefix: "/opt/npm-global",
  });
  assert.deepEqual(classifyInstall("/home/dev/.local/share/claude/versions/2.1.346", h.home), { install_kind: "native", prefix: null });
  assert.deepEqual(classifyInstall("/usr/games/claude", h.home), { install_kind: "unknown", prefix: null });
});

test("inspect: 没装是 none;装了报路径、版本、安装方式与前缀", async (t) => {
  const h = harness(t, true);
  assert.deepEqual(await installer(h).inspect(), {
    found: false, command: "claude", bin: null, version: null, install_kind: "none", prefix: null, job: null,
  });
  const prefix = join(h.home, "custom-global");
  const bin = fakeGlobalInstall(h, prefix);
  const found = await installer(h).inspect();
  assert.equal(found.found, true);
  assert.equal(found.bin, bin);
  assert.equal(found.version, "2.1.341");
  assert.equal(found.install_kind, "npm_global");
  assert.equal(found.prefix, prefix);
});

test("inspect: 配置了 claude_command 就按它找(哪怕 PATH 上没有)", async (t) => {
  const h = harness(t, true);
  const custom = join(h.home, "elsewhere", "claude");
  mkdirSync(join(h.home, "elsewhere"), { recursive: true });
  exec(custom);
  h.config = { claude_command: custom };
  const info = await installer(h).inspect();
  assert.equal(info.found, true);
  assert.equal(info.command, custom);
  assert.equal(info.bin, custom);
});

test("没装 + 守护进程跑在平台 node 上:装进平台 node 目录(PATH 首位),不写 claude_command", async (t) => {
  const h = harness(t, true);
  h.onInstall = () => exec(join(h.nodeBin, "claude")); // npm 在前缀下建出 bin/claude
  const node = installer(h);
  const started = await node.upgrade();
  assert.equal(started.job?.state, "running", "立刻返回,任务后台跑");
  const info = await settled(node);
  const step = h.steps.find((s) => s.label.startsWith("npm install"));
  assert.ok(step);
  assert.equal(step.file, join(h.nodeBin, "node"), "用守护进程自己的 node 跑 npm");
  assert.equal(step.args[step.args.indexOf("--prefix") + 1], join(h.home, "node"));
  assert.equal(step.args.includes("@anthropic-ai/claude-code@latest"), true);
  assert.equal(step.env.PATH?.startsWith(h.nodeBin), true);
  assert.deepEqual(h.savedCommands, []);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.before_version, null);
  assert.equal(info.job?.after_version, "2.1.346");
  assert.equal(info.job?.changed, true);
  assert.equal(info.job?.lines.at(-1), "完成:未安装 → 2.1.346");
  assert.equal(info.found, true, "装完 inspect 就能找到");
});

test("没装 + 守护进程跑在用户自己的 node 上:装到平台独立目录,并把 claude_command 指过去", async (t) => {
  const h = harness(t, false);
  h.onInstall = () => {
    mkdirSync(join(h.home, "claude", "bin"), { recursive: true });
    exec(join(h.home, "claude", "bin", "claude"));
  };
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  const step = h.steps.find((s) => s.label.startsWith("npm install"));
  assert.equal(step?.args[step.args.indexOf("--prefix") + 1], join(h.home, "claude"), "不碰用户 node 的全局目录");
  assert.deepEqual(h.savedCommands, [join(h.home, "claude", "bin", "claude")]);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.after_version, "2.1.346");
  assert.equal(info.bin, join(h.home, "claude", "bin", "claude"), "此后会话启动的就是它");
});

test("已装(节点自带的 npm 全局):用原前缀原地升级,不改路径、不写 claude_command", async (t) => {
  const h = harness(t, true);
  const prefix = join(h.home, "custom-global");
  const bin = fakeGlobalInstall(h, prefix);
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  const step = h.steps.find((s) => s.label.startsWith("npm install"));
  assert.equal(step?.args[step.args.indexOf("--prefix") + 1], prefix, "前缀是用户原来的");
  assert.deepEqual(h.savedCommands, []);
  assert.equal(info.bin, bin, "沿用原路径");
  assert.equal(info.prefix, prefix);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.changed, true);
  assert.equal(info.job?.lines.at(-1), "完成:2.1.341 → 2.1.346");
});

test("防重入:任务在跑时重复调用返回同一个任务,npm 只跑一次", async (t) => {
  const h = harness(t, true);
  fakeGlobalInstall(h, join(h.home, "custom-global"));
  let release: () => void = () => {};
  h.onInstall = () => new Promise<void>((resolve) => {
    release = resolve;
  });
  const node = installer(h);
  const first = await node.upgrade();
  const second = await node.upgrade();
  assert.equal(first.job?.state, "running");
  assert.equal(second.job?.started_at_ms, first.job?.started_at_ms);
  assert.equal(h.steps.filter((s) => s.label.startsWith("npm install")).length, 1);
  release();
  const info = await settled(node);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
});

test("已是最新:changed=false,照样 done", async (t) => {
  const h = harness(t, true);
  fakeGlobalInstall(h, join(h.home, "custom-global"));
  h.version = "2.1.346";
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.changed, false);
  assert.equal(info.job?.lines.at(-1), "已是最新(2.1.346),无需改动");
});

test("已装(官方原生安装器):走 claude update,不碰 npm", async (t) => {
  const h = harness(t, true);
  const local = join(h.home, "dev", ".local");
  const versions = join(local, "share", "claude", "versions");
  mkdirSync(join(local, "bin"), { recursive: true });
  mkdirSync(versions, { recursive: true });
  exec(join(versions, "2.1.341"));
  symlinkSync(join(versions, "2.1.341"), join(local, "bin", "claude"));
  h.pathDirs.unshift(join(local, "bin"));
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.ok(h.steps.some((s) => s.label === "claude update"));
  assert.equal(h.steps.some((s) => s.label.startsWith("npm install")), false);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.after_version, "2.1.400");
});

test("已装但认不出安装方式:不动,把路径报出来", async (t) => {
  const h = harness(t, true);
  const bin = join(h.pathDirs[1], "claude");
  exec(bin);
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.equal(h.steps.some((s) => s.label !== "claude --version"), false, "不跑任何安装/升级命令");
  assert.equal(info.job?.state, "failed");
  assert.match(info.job?.error ?? "", new RegExp(`认不出 ${bin} 的安装方式`));
});

test("节点配置了 claude_command 但文件不在:报配置错误,不替它另装一份", async (t) => {
  const h = harness(t, true);
  h.config = { claude_command: "/opt/custom/claude" };
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.equal(info.job?.state, "failed");
  assert.match(info.job?.error ?? "", /claude_command 不存在:\/opt\/custom\/claude/);
  assert.equal(h.steps.length, 0);
});

test("命令失败:任务 failed,带上退出码与输出尾部,上报版本不变", async (t) => {
  const h = harness(t, true);
  fakeGlobalInstall(h, join(h.home, "custom-global"));
  h.exitCode = 1;
  h.output = "npm ERR! code ECONNRESET\nnpm ERR! network unreachable";
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.equal(info.job?.state, "failed");
  assert.match(info.job?.error ?? "", /退出码 1:.*ECONNRESET/s);
  assert.ok(info.job?.lines.includes("npm ERR! code ECONNRESET"), "过程输出逐行可见");
  assert.equal(info.version, "2.1.341");
});

test("对原前缀没有写权限:不动手,给出手动命令", { skip: process.geteuid?.() === 0 ? "root 对任何目录都有写权限" : false }, async (t) => {
  const h = harness(t, true);
  const prefix = join(h.home, "custom-global");
  fakeGlobalInstall(h, prefix);
  chmodSync(prefix, 0o555);
  try {
    const node = installer(h);
    await node.upgrade();
    const info = await settled(node);
    assert.equal(h.steps.some((s) => s.label.startsWith("npm install")), false);
    assert.equal(info.job?.state, "failed");
    assert.match(info.job?.error ?? "", /没有写权限.*npm install -g @anthropic-ai\/claude-code@latest/);
  } finally {
    chmodSync(prefix, 0o755); // 先于夹具清理恢复,否则临时目录删不掉
  }
});

test("日志只留尾部,累计行数照涨:跟随方按 lines_total 算增量不会错位", async (t) => {
  const h = harness(t, true);
  fakeGlobalInstall(h, join(h.home, "custom-global"));
  h.emit = 250;
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.lines.length, 200, "超过上限只留最后 200 行");
  assert.equal(info.job?.lines_total, 252, "250 行输出 + 命令行 + 完成行,一行不少地记数");
  assert.equal(info.job?.lines.at(-2), "line 250");
  assert.equal(info.job?.lines.at(0), "line 52");
});
