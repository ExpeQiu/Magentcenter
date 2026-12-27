/** 超级AI 当前对话编号。新对话只换这个编号，右侧事件列表仍保留历史。 */

export const SESSION_KEY = "super-ai-session";
export const THREAD_KEY = "super-ai-thread";

export function newSessionId(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function storage(): Storage | null {
  if (typeof sessionStorage === "undefined") return null;
  return sessionStorage;
}

export function readSessionId(): string {
  const store = storage();
  if (!store) return newSessionId();
  const existing = (store.getItem(SESSION_KEY) || "").trim();
  if (existing) return existing;
  const id = newSessionId();
  store.setItem(SESSION_KEY, id);
  return id;
}

export function startNewSession(): string {
  const store = storage();
  const id = newSessionId();
  if (!store) return id;
  store.setItem(SESSION_KEY, id);
  store.removeItem(THREAD_KEY);
  return id;
}
