import assert from "node:assert/strict";
import test from "node:test";
import { SESSION_KEY, THREAD_KEY, readSessionId, startNewSession } from "./session.ts";

function installStorage() {
  const data = new Map<string, string>();
  const sessionStorage = {
    getItem(key: string) {
      return data.has(key) ? data.get(key)! : null;
    },
    setItem(key: string, value: string) {
      data.set(key, String(value));
    },
    removeItem(key: string) {
      data.delete(key);
    },
  };
  Object.defineProperty(globalThis, "sessionStorage", {
    value: sessionStorage,
    configurable: true,
  });
  return sessionStorage;
}

test("readSessionId keeps the current conversation id", () => {
  const store = installStorage();
  store.setItem(SESSION_KEY, "session-keep");
  assert.equal(readSessionId(), "session-keep");
  assert.equal(readSessionId(), "session-keep");
});

test("startNewSession replaces the id and clears the local thread", () => {
  const store = installStorage();
  store.setItem(SESSION_KEY, "session-old");
  store.setItem(THREAD_KEY, JSON.stringify([{ id: "1", role: "user", text: "旧对话" }]));
  const next = startNewSession();
  assert.notEqual(next, "session-old");
  assert.equal(store.getItem(SESSION_KEY), next);
  assert.equal(store.getItem(THREAD_KEY), null);
  assert.equal(readSessionId(), next);
});
