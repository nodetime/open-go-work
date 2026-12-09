import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { AssessmentSchema } from "@ogw/open-workd-protocol";
import { fakeReadyAssessment, nodeCapabilities } from "../src/doctor/fake.ts";
import { runDoctor } from "../src/doctor/run.ts";
import { fakeProbe } from "./doctor-fakes.ts";

const FAKE_ENV = { OPEN_WORKD_DOCTOR_FAKE: "ready" };
const FAKE_FIXTURE = new URL("../../../packages/open-workd-protocol/fixtures/valid/Assessment.doctor-fake.json", import.meta.url);

test("should return a ready assessment carrying the doctor_fake marker when the fake env is set", async () => {
  const assessment = await runDoctor({ probe: fakeProbe({ platform: "win32" }), workDir: "/x", env: FAKE_ENV });
  assert.equal(AssessmentSchema.safeParse(assessment).success, true);
  assert.equal(assessment.verdict, "ready");
  assert.deepEqual(assessment.items.map((item) => item.id), ["doctor_fake"]);
});

test("should add no doctor_fake marker when the fake env is unset", async () => {
  const assessment = await runDoctor({ probe: fakeProbe(), workDir: "/x", env: {} });
  assert.equal(assessment.items.some((item) => item.id === "doctor_fake"), false);
});

test("should advertise the doctor-fake capability only when the fake env is set", () => {
  assert.deepEqual(nodeCapabilities(FAKE_ENV), ["doctor-fake"]);
  assert.deepEqual(nodeCapabilities({}), []);
  assert.deepEqual(nodeCapabilities({ OPEN_WORKD_DOCTOR_FAKE: "1" }), []);
});

test("should produce exactly the shared doctor-fake fixture when building the fake assessment", () => {
  // The control plane's default-config rejection test uses this same fixture, so the two sides cannot drift.
  const fixture = JSON.parse(readFileSync(FAKE_FIXTURE, "utf8")) as { checked_at: string };
  assert.deepEqual(fakeReadyAssessment(Date.parse(fixture.checked_at)), fixture);
});
