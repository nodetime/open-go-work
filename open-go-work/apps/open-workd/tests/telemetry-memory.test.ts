import assert from "node:assert/strict";
import { test } from "node:test";
import { parseMeminfoAvailable, sampleMemory } from "../src/telemetry/memory.ts";

const KIB = 1024;

test("should read MemAvailable in bytes when /proc/meminfo is parsed", () => {
  const text = "MemTotal:        8000000 kB\nMemFree:          100000 kB\nMemAvailable:    3000000 kB\n";
  assert.equal(parseMeminfoAvailable(text), 3_000_000 * KIB);
});

test("should return undefined when MemAvailable is missing or malformed", () => {
  assert.equal(parseMeminfoAvailable("MemTotal: 1 kB\n"), undefined);
  assert.equal(parseMeminfoAvailable("MemAvailable: abc kB\n"), undefined);
});

test("should prefer MemAvailable over freemem when the probe provides it", () => {
  const sample = sampleMemory({
    totalmem: () => 8 * KIB * KIB * KIB,
    freemem: () => 100,
    rss: () => 5_000,
    readMeminfo: () => "MemAvailable: 1024 kB\n",
  });
  assert.deepEqual(sample, { total_bytes: 8 * KIB * KIB * KIB, available_bytes: 1024 * KIB, process_rss_bytes: 5_000 });
});

test("should fall back to freemem when /proc/meminfo is unreadable", () => {
  const sample = sampleMemory({
    totalmem: () => 1000,
    freemem: () => 400,
    rss: () => 10,
    readMeminfo: () => {
      throw new Error("ENOENT");
    },
  });
  assert.equal(sample.available_bytes, 400);
});

test("should clamp available to total when the source reports more than total", () => {
  const sample = sampleMemory({ totalmem: () => 1000, freemem: () => 5000, rss: () => 1, readMeminfo: () => undefined });
  assert.equal(sample.available_bytes, 1000);
});
