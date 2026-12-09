import assert from "node:assert/strict";
import { test } from "node:test";
import { PROTOCOL_VERSION } from "@ogw/open-workd-protocol";

test("should import protocol package via file link when node strips types directly", () => {
  assert.equal(PROTOCOL_VERSION, 1);
});
