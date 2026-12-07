import assert from "node:assert/strict";
import test from "node:test";
import { EVENT_CLUSTER_GAP_MS, groupEvents } from "./event-groups.ts";
import type { SuperEvent } from "./event-groups.ts";

const session = "imp-ios-f1829ed1-ab45-4ee4-a80c-acd5d54be34d";

function turn(id: string, at: number, request: string, sessionId = session): SuperEvent {
  return { id, at, request, reply: `${request}-回复`, source: "云端", sessionId };
}

test("nearby turns in one session collapse into one event", () => {
  const t0 = Date.parse("2026-12-05T19:34:00+08:00");
  const groups = groupEvents([
    turn("c", t0 + 60_000, "你可以找其他智能体帮忙"),
    turn("a", t0, "明天天气怎么样啊"),
    turn("b", t0 + 30_000, "宁波"),
  ]);
  assert.equal(groups.length, 1);
  assert.deepEqual(
    groups[0].turns.map((item) => item.request),
    ["明天天气怎么样啊", "宁波", "你可以找其他智能体帮忙"]
  );
  assert.equal(groups[0].startedAt, t0);
  assert.equal(groups[0].at, t0 + 60_000);
});

test("a gap longer than 15 minutes starts a new event", () => {
  const t0 = Date.parse("2026-12-05T19:34:00+08:00");
  const groups = groupEvents([
    turn("a", t0, "明天天气怎么样啊"),
    turn("b", t0 + EVENT_CLUSTER_GAP_MS + 1, "另起一段"),
  ]);
  assert.equal(groups.length, 2);
});

test("different sessions stay separate even when timestamps are close", () => {
  const t0 = Date.parse("2026-12-05T19:34:00+08:00");
  const groups = groupEvents([
    turn("a", t0, "甲", "session-a"),
    turn("b", t0 + 5_000, "乙", "session-b"),
  ]);
  assert.equal(groups.length, 2);
});

test("turns without a session id are not merged", () => {
  const t0 = Date.parse("2026-12-05T19:34:00+08:00");
  const groups = groupEvents([
    turn("a", t0, "甲", ""),
    turn("b", t0 + 5_000, "乙", ""),
  ]);
  assert.equal(groups.length, 2);
});

test("a later turn rejoins its own session when another session is in between", () => {
  const t0 = Date.parse("2026-12-05T19:34:00+08:00");
  const groups = groupEvents([
    turn("a1", t0, "天气", "session-a"),
    turn("b1", t0 + 10_000, "别的", "session-b"),
    turn("a2", t0 + 20_000, "宁波", "session-a"),
  ]);
  assert.equal(groups.length, 2);
  const weather = groups.find((group) => group.turns.some((item) => item.id === "a1"));
  assert.deepEqual(
    weather?.turns.map((item) => item.id),
    ["a1", "a2"]
  );
});
