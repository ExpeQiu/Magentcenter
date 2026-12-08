import assert from "node:assert/strict";
import test from "node:test";
import { deviceBadge } from "./device-badge.ts";

test("device badges follow how the endpoint is attached", () => {
  assert.equal(deviceBadge("", false, "cloud"), "cloud");
  assert.equal(deviceBadge("voice", false), "voice");
  assert.equal(deviceBadge("mcp", false), "platform");
  assert.equal(deviceBadge("local", true), "local");
  assert.equal(deviceBadge("plugin", false), "edge");
  assert.equal(deviceBadge("plugin", true), "local");
});
