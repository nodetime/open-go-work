import { readFileSync } from "node:fs";
import { freemem, totalmem } from "node:os";

const KIB = 1024;
const MEMINFO_PATH = "/proc/meminfo";
const MEM_AVAILABLE_LINE = /^MemAvailable:\s+(\d+)\s*kB\s*$/m;

export interface MemorySample {
  total_bytes: number;
  available_bytes: number;
  process_rss_bytes: number;
}

export interface MemoryProbe {
  totalmem(): number;
  freemem(): number;
  rss(): number;
  /** /proc/meminfo 原文;非 Linux 或不可读时返回 undefined 或抛错,回退 freemem。 */
  readMeminfo(): string | undefined;
}

const SYSTEM_PROBE: MemoryProbe = {
  totalmem,
  freemem,
  rss: () => process.memoryUsage.rss(),
  readMeminfo: () => readFileSync(MEMINFO_PATH, "utf8"),
};

export function parseMeminfoAvailable(text: string): number | undefined {
  const match = MEM_AVAILABLE_LINE.exec(text);
  return match?.[1] === undefined ? undefined : Number(match[1]) * KIB;
}

function availableBytes(probe: MemoryProbe): number {
  try {
    const text = probe.readMeminfo();
    const parsed = text === undefined ? undefined : parseMeminfoAvailable(text);
    if (parsed !== undefined) return parsed;
  } catch {
    // 非 Linux 或 /proc 不可读:退回 os.freemem(macOS/Windows 上偏保守,但可用)
  }
  return probe.freemem();
}

/** 采样内存。可用内存优先取 Linux 的 MemAvailable(含可回收缓存),os.freemem 在 Linux 上会严重低估。 */
export function sampleMemory(probe: MemoryProbe = SYSTEM_PROBE): MemorySample {
  const total = probe.totalmem();
  return {
    total_bytes: total,
    available_bytes: Math.min(availableBytes(probe), total),
    process_rss_bytes: probe.rss(),
  };
}
