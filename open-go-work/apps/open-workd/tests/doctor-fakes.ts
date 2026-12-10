import type { ExecResult, Probe } from "../src/doctor/probe.ts";

const GIB = 1024 ** 3;

export const DOCKER_INFO_JSON = '["name=seccomp,profile=builtin","name=rootless"]';

type ExecHandler = (args: string[]) => ExecResult;

export interface FakeOptions {
  platform?: string;
  arch?: string;
  nodeVersion?: string;
  totalMem?: number;
  free?: number;
  accessOk?: boolean;
  exec?: Record<string, ExecHandler>;
  now?: number;
  username?: string;
  /** undefined = node-pty loads fine. */
  ptyLoadError?: string;
}

export function ok(stdout: string): ExecResult {
  return { code: 0, stdout, stderr: "" };
}

export function fail(stderr = "boom", code = 1): ExecResult {
  return { code, stdout: "", stderr };
}

function healthyExec(): Record<string, ExecHandler> {
  return {
    ldd: () => ok("ldd (Debian GLIBC 2.36-9) 2.36\n"),
    docker: (args) => {
      if (args[0] === "version") return ok('{"Client":{"Version":"27.0.0"},"Server":{"Version":"27.0.0"}}');
      if (args[0] === "compose") return ok("Docker Compose version v2.29.1\n");
      if (args.includes("{{json .SecurityOptions}}")) return ok(DOCKER_INFO_JSON);
      if (args.includes("{{.DockerRootDir}}")) return ok("/var/lib/docker\n");
      return ok("info");
    },
    claude: () => ok("2.1.5 (Claude Code)\n"),
    git: () => ok("git version 2.43.0\n"),
    systemctl: () => ok("running\n"),
    loginctl: () => ok("Linger=yes\n"),
  };
}

export function fakeProbe(options: FakeOptions = {}): Probe {
  const handlers = { ...healthyExec(), ...options.exec };
  return {
    exec: async (cmd, args) => {
      const handler = handlers[cmd];
      return handler ? handler(args) : { code: -1, stdout: "", stderr: `spawn ${cmd} ENOENT` };
    },
    platform: () => options.platform ?? "linux",
    arch: () => options.arch ?? "x64",
    nodeVersion: () => options.nodeVersion ?? "24.1.0",
    totalMem: () => options.totalMem ?? 8 * GIB,
    freeBytes: async () => options.free ?? 100 * GIB,
    access: async () => options.accessOk ?? true,
    username: () => options.username ?? "tester",
    ptyLoadError: async () => options.ptyLoadError,
    now: () => options.now ?? Date.parse("2026-12-10T00:00:00Z"),
  };
}
