import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import {
  classifyInstall,
  ClaudeInstaller,
  launchCommand,
  npmToolchain,
  platformClaudeBin,
  resolveClaudeBin,
  type ClaudeDetection,
  type ProcessStep,
} from "../src/exec/claude-install.ts";
import type { NodeConfig } from "../src/link/node-config.ts";
import type { NodeLayout } from "../src/paths.ts";
import { describeClaude } from "../src/identity/status.ts";

/** Claude Code 的探测/安装/升级。原则:纳管不等于接管——平台不谋求 CC 装在哪,只认路径;
 *  机器上原有的就用原有的、按原有的路升级;没有才按平台的逻辑装。
 *  全部用临时目录与假执行器,不碰机器上真实的 npm / claude。 */

const exec = (path: string) => writeFileSync(path, "#!/bin/sh\n", { mode: 0o755 });

interface Harness {
  home: string;
  layout: NodeLayout;
  /** 守护进程 node 所在目录 */
  nodeBin: string;
  /** 守护进程的 PATH:测试在构造 installer 之前调整 */
  pathDirs: string[];
  config: NodeConfig;
  /** 交给装配层落库的探测快照 */
  records: ClaudeDetection[];
  steps: ProcessStep[];
  /** 假装的已装版本;null = --version 失败 */
  version: string | null;
  exitCode: number;
  output: string;
  /** 安装步骤要产出的行数(测日志上限) */
  emit: number;
  onInstall: (step: ProcessStep) => Promise<void> | void;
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
  exec(join(nodeBin, "..", "lib", "node_modules", "npm", "bin", "npm-cli.js")); // PATH 上的 npm 解析过来要可执行
  return {
    home,
    layout: { home, configFile: join(home, "config.json") } as NodeLayout,
    nodeBin,
    pathDirs: [nodeBin, pathDir],
    config: {},
    records: [],
    steps: [],
    version: "2.1.341",
    exitCode: 0,
    output: "",
    emit: 0,
    onInstall: () => {},
  };
}

function installer(h: Harness): ClaudeInstaller {
  return new ClaudeInstaller({
    layout: h.layout,
    config: () => h.config,
    record: (detection) => {
      h.records.push(detection);
    },
    execPath: join(h.nodeBin, "node"),
    env: { PATH: h.pathDirs.join(":") },
    now: () => 1797100000000,
    run: async (step, onLine) => {
      h.steps.push(step);
      if (step.label === "claude --version") {
        return h.version === null ? { code: 1, output: "boom" } : { code: 0, output: `${h.version} (Claude Code)\n` };
      }
      for (let i = 1; i <= h.emit; i += 1) onLine(`line ${i}`);
      for (const line of h.output.split("\n")) if (line) onLine(line);
      if (step.label.startsWith("npm install")) {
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
 *  即「机器上原本就装了 claude,会话启动的会是它」。 */
function fakeGlobalInstall(h: Harness, prefix: string): string {
  const pkg = join(prefix, "lib", "node_modules", "@anthropic-ai", "claude-code");
  mkdirSync(pkg, { recursive: true });
  exec(join(pkg, "cli.js")); // 真实入口文件带可执行位:isExecutableFile 顺着链接看目标
  mkdirSync(join(prefix, "bin"), { recursive: true });
  symlinkSync(join(pkg, "cli.js"), join(prefix, "bin", "claude"));
  h.pathDirs.unshift(join(prefix, "bin"));
  return join(prefix, "bin", "claude");
}

// ---------------------------------------------------------------- 探测:只认路径
test("resolveClaudeBin: 显式路径 → 机器 PATH 上原有的 → 平台自己装的那份", (t) => {
  const h = harness(t, true);
  const explicit = join(h.pathDirs[1], "claude");
  assert.equal(resolveClaudeBin(explicit, { PATH: "" }, h.home), null, "不存在的显式路径不回落");
  exec(explicit);
  assert.equal(resolveClaudeBin(explicit, { PATH: "" }, h.home), explicit, "显式路径不查 PATH");

  assert.equal(resolveClaudeBin("claude", { PATH: "/nonexistent" }, h.home), null, "哪都没有");
  mkdirSync(join(h.home, "claude", "bin"), { recursive: true });
  exec(platformClaudeBin(h.home));
  assert.equal(resolveClaudeBin("claude", { PATH: "/nonexistent" }, h.home), platformClaudeBin(h.home), "PATH 上没有才用平台那份");

  const original = join(h.pathDirs[1], "claude");
  exec(original);
  assert.equal(resolveClaudeBin("claude", { PATH: h.pathDirs.join(":") }, h.home), original, "机器上原有的优先于平台那份");
});

test("launchCommand: PATH 上有就原样交出去(不改机器原有行为),没有才落到平台那份的绝对路径", (t) => {
  const h = harness(t, true);
  assert.equal(launchCommand({}, h.layout, { PATH: h.pathDirs.join(":") }), "claude", "没装:照旧让 spawn 报找不到");
  mkdirSync(join(h.home, "claude", "bin"), { recursive: true });
  exec(platformClaudeBin(h.home));
  assert.equal(launchCommand({}, h.layout, { PATH: h.pathDirs.join(":") }), platformClaudeBin(h.home));
  const original = join(h.pathDirs[1], "claude");
  exec(original);
  assert.equal(launchCommand({}, h.layout, { PATH: h.pathDirs.join(":") }), "claude");
  assert.equal(launchCommand({ claude_command: "/opt/custom/claude" }, h.layout, { PATH: "" }), "/opt/custom/claude", "显式配置原样");
});

test("classifyInstall: 平台目录 / npm 全局 / 原生安装器 / 认不出", (t) => {
  const h = harness(t, true);
  assert.deepEqual(classifyInstall(join(h.home, "node", "lib", "node_modules", "@anthropic-ai", "claude-code", "cli.js"), h.home), {
    install_kind: "managed",
    prefix: join(h.home, "node"),
  });
  assert.deepEqual(classifyInstall(join(h.home, "claude", "lib", "node_modules", "@anthropic-ai", "claude-code", "cli.js"), h.home), {
    install_kind: "managed",
    prefix: join(h.home, "claude"),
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

// ---------------------------------------------------------------- npm 工具链:走原有的
test("npmToolchain: 优先那份安装同一前缀下的 node/npm,其次机器 PATH 上的 npm,最后才是守护进程自己的", (t) => {
  const h = harness(t, true);
  const prefix = join(h.home, "nvm-node");
  mkdirSync(join(prefix, "bin"), { recursive: true });
  mkdirSync(join(prefix, "lib", "node_modules", "npm", "bin"), { recursive: true });
  exec(join(prefix, "bin", "node"));
  writeFileSync(join(prefix, "lib", "node_modules", "npm", "bin", "npm-cli.js"), "");
  const own = npmToolchain(prefix, { PATH: "" }, join(h.nodeBin, "node"));
  assert.equal(own.file, join(prefix, "bin", "node"), "用它的 node");
  assert.equal(own.npmCli, join(prefix, "lib", "node_modules", "npm", "bin", "npm-cli.js"), "用它的 npm");

  // 前缀下没有自带 npm(比如 --prefix 装到自定义目录):退回机器 PATH 上的 npm
  const cli = join(h.home, "node", "lib", "node_modules", "npm", "bin", "npm-cli.js");
  symlinkSync(cli, join(h.nodeBin, "npm"));
  const viaPath = npmToolchain(join(h.home, "custom"), { PATH: [h.nodeBin].join(":") }, "/nowhere/node");
  assert.equal(viaPath.npmCli, cli, "解析链接,拿到真正的 npm-cli.js");
  assert.equal(viaPath.file, join(h.nodeBin, "node"), "npm 旁边的 node");
  // 兜底:守护进程自己的
  const fallback = npmToolchain(join(h.home, "custom"), { PATH: "" }, join(h.nodeBin, "node"));
  assert.deepEqual(fallback, { file: join(h.nodeBin, "node"), npmCli: cli });
});

// ---------------------------------------------------------------- inspect 与落库
test("inspect: 没装是 none;装了报路径、版本、安装方式与前缀;结果有变化才回调落库", async (t) => {
  const h = harness(t, true);
  const node = installer(h);
  assert.deepEqual(await node.inspect(), {
    found: false, command: "claude", bin: null, version: null, install_kind: "none", prefix: null, job: null,
  });
  await node.inspect();
  assert.equal(h.records.length, 1, "同样的探测结果不重复落库");
  assert.deepEqual(
    { ...h.records[0], detected_at_ms: 0 },
    { found: false, command: "claude", bin: null, version: null, install_kind: "none", prefix: null, detected_at_ms: 0 },
  );
  const prefix = join(h.home, "custom-global");
  const bin = fakeGlobalInstall(h, prefix);
  const found = await installer(h).inspect();
  assert.equal(found.found, true);
  assert.equal(found.bin, bin);
  assert.equal(found.version, "2.1.341");
  assert.equal(found.install_kind, "npm_global");
  assert.equal(found.prefix, prefix);
  assert.equal(h.records.at(-1)?.bin, bin, "位置变了就再记一次");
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

test("describeClaude: 节点库里记的探测结果怎么给主人看", () => {
  assert.equal(describeClaude(undefined), "not detected");
  assert.equal(describeClaude("{broken"), "not detected");
  assert.equal(describeClaude(JSON.stringify({ found: false, bin: null })), "not installed");
  assert.equal(
    describeClaude(JSON.stringify({ found: true, bin: "/usr/local/bin/claude", version: "2.1.346", install_kind: "npm_global" })),
    "/usr/local/bin/claude (2.1.346, npm_global)",
  );
});

// ---------------------------------------------------------------- 没装:按平台的逻辑装
test("没装 + 守护进程跑在平台 node 上:装进平台 node 目录(PATH 首位),不动任何配置", async (t) => {
  const h = harness(t, true);
  h.onInstall = () => exec(join(h.nodeBin, "claude")); // npm 在前缀下建出 bin/claude
  const node = installer(h);
  const started = await node.upgrade();
  assert.equal(started.job?.state, "running", "立刻返回,任务后台跑");
  const info = await settled(node);
  const step = h.steps.find((s) => s.label.startsWith("npm install"));
  assert.ok(step);
  assert.equal(step.file, join(h.nodeBin, "node"));
  assert.equal(step.args[0], join(h.nodeBin, "..", "lib", "node_modules", "npm", "bin", "npm-cli.js"));
  assert.equal(step.args[step.args.indexOf("--prefix") + 1], join(h.home, "node"));
  assert.equal(step.args.includes("@anthropic-ai/claude-code@latest"), true);
  assert.deepEqual(h.config, {}, "节点配置一个字没动");
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.job?.before_version, null);
  assert.equal(info.job?.after_version, "2.1.346");
  assert.equal(info.job?.changed, true);
  assert.equal(info.job?.lines.at(-1), "完成:未安装 → 2.1.346");
  assert.equal(info.found, true, "装完 inspect 就能找到");
});

test("没装 + 守护进程跑在机器原有的 node 上:装到平台自己的目录,不改节点配置,会话照样找得到", async (t) => {
  const h = harness(t, false);
  h.onInstall = () => {
    mkdirSync(join(h.home, "claude", "bin"), { recursive: true });
    exec(platformClaudeBin(h.home));
  };
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  const step = h.steps.find((s) => s.label.startsWith("npm install"));
  assert.equal(step?.args[step.args.indexOf("--prefix") + 1], join(h.home, "claude"), "不去动机器原有 node 的全局目录");
  assert.deepEqual(h.config, {}, "不往节点配置里写 claude_command");
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.equal(info.bin, platformClaudeBin(h.home));
  assert.equal(info.install_kind, "managed");
  assert.equal(info.prefix, join(h.home, "claude"));
  // 会话启动走同一套解析:PATH 上没有 → 落到平台那份
  assert.equal(launchCommand({}, h.layout, { PATH: h.pathDirs.join(":") }), platformClaudeBin(h.home));
  // 机器主人后来自己装了一份在 PATH 上:就用他的
  const mine = join(h.pathDirs[1], "claude");
  exec(mine);
  assert.equal(launchCommand({}, h.layout, { PATH: h.pathDirs.join(":") }), "claude");
  assert.equal((await node.inspect()).bin, mine);
});

// ---------------------------------------------------------------- 已装:用原有的位置、走原有的路
test("已装(机器自带的 npm 全局):用原前缀和它原有的 node/npm 原地升级,不碰别的", async (t) => {
  const h = harness(t, true);
  const prefix = join(h.home, "custom-global");
  mkdirSync(join(prefix, "bin"), { recursive: true });
  mkdirSync(join(prefix, "lib", "node_modules", "npm", "bin"), { recursive: true });
  writeFileSync(join(prefix, "lib", "node_modules", "npm", "bin", "npm-cli.js"), "");
  exec(join(prefix, "bin", "node"));
  const bin = fakeGlobalInstall(h, prefix);
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  const step = h.steps.find((s) => s.label.startsWith("npm install"));
  assert.equal(step?.args[step.args.indexOf("--prefix") + 1], prefix, "前缀是机器上原有的");
  assert.equal(step?.file, join(prefix, "bin", "node"), "用它自己的 node");
  assert.equal(step?.args[0], join(prefix, "lib", "node_modules", "npm", "bin", "npm-cli.js"), "用它自己的 npm");
  assert.equal(h.steps.some((s) => s.file === join(h.nodeBin, "node") && s.label.startsWith("npm")), false, "平台自己的 node/npm 不出场");
  assert.deepEqual(h.config, {});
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

test("npm 的 install-scripts 提示:成功后补一句说明,免得看的人以为脚本被跳过", async (t) => {
  const h = harness(t, true);
  fakeGlobalInstall(h, join(h.home, "custom-global"));
  h.output = "npm warn install-scripts 1 package has install scripts not yet covered by allowScripts";
  const node = installer(h);
  await node.upgrade();
  const info = await settled(node);
  assert.equal(info.job?.state, "done", info.job?.error ?? "");
  assert.ok(info.job?.lines.at(-1)?.includes("install-scripts 提示无需处理"), info.job?.lines.at(-1));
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
