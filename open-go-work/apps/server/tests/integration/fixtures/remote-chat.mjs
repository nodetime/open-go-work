#!/usr/bin/env node
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createInterface } from "node:readline";

// Only the node receives this fixture as claude_command. A local fallback cannot produce this result.
const path = join(process.cwd(), "note.txt");
const sid = process.env.OGW_CC_SID;
const oldText = readFileSync(path, "utf8").trim();
const reply = "Edited on the node";
if (!sid || process.env.ANTHROPIC_API_KEY || process.env.ANTHROPIC_BASE_URL) {
  throw new Error("expected an identified subscription session");
}
const emit = (frame) => process.stdout.write(`${JSON.stringify(frame)}\n`);
emit({ type: "system", subtype: "init", session_id: sid });
let uuid;
if (process.argv.includes("--input-format")) {
  const lines = createInterface({ input: process.stdin, terminal: false });
  const { value } = await lines[Symbol.asyncIterator]().next();
  const user = JSON.parse(value);
  if (user.type !== "user" || !user.message.content.includes("edit note")) throw new Error("wrong pooled input");
  uuid = user.uuid;
}
emit({ type: "assistant", message: { content: [{ type: "tool_use", id: "edit1", name: "Edit",
  input: { file_path: path, old_string: oldText, new_string: "after" } }] } });
writeFileSync(path, "after\n");
emit({ type: "user", message: { content: [{ type: "tool_result", tool_use_id: "edit1", content: "ok" }] },
  tool_use_result: { filePath: path, oldString: oldText, newString: "after",
    structuredPatch: [{ oldStart: 1, oldLines: 1, newStart: 1, newLines: 1, lines: [`-${oldText}`, "+after"] }] } });
emit({ type: "assistant", message: { content: [{ type: "text", text: reply }] } });
emit({ type: "result", subtype: "success", result: reply, session_id: sid, is_error: false, user_message_uuids: uuid ? [uuid] : [] });
