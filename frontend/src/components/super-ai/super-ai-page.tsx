"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Avatar, type AvatarPhase } from "@/components/super-ai/avatar";
import { OverviewStrip } from "@/components/super-ai/overview-strip";
import { readSessionId, startNewSession } from "@/components/super-ai/session";
import { TextBoard, type SuperEvent } from "@/components/super-ai/text-board";
import {
  api,
  type SuperAiPending,
  type SuperAiTurnResponse,
} from "@/lib/api";
import { getLastWorkspaceSlug } from "@/lib/context/workspace-context";
import { storedEndpointMode, CLOUD_TERMINAL_LABEL, MODE_LABEL } from "@/lib/endpoint-mode";
import { paths } from "@/lib/paths";
import type { TaskInfo } from "@/lib/types";

interface SpeechResultEvent {
  results: ArrayLike<ArrayLike<{ transcript: string }>>;
}

interface SpeechRec {
  lang: string;
  interimResults: boolean;
  onresult: ((ev: SpeechResultEvent) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

type SpeechCtor = new () => SpeechRec;

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  service?: string;
  href?: string;
  taskId?: string;
  taskStatus?: string;
}

const GREETING =
  "我是超级AI。可以直接聊天，也可以把事情交给已绑定的智能体。查任务、知识、技能和系统仍用原来的说法。分配任务会直接执行。";

const CHIPS = ["有哪些进行中的任务", "有哪些技能", "系统是否正常", "最近产出"];
const MOCK_UTTERANCE = "有哪些进行中的任务";
const THREAD_KEY = "super-ai-thread";
const EVENTS_KEY = "super-ai-events";
const INPUT_MODE_KEY = "super-ai-input-mode";

type InputMode = "voice" | "text";

const TASK_LABEL: Record<string, string> = {
  queued: "排队",
  running: "执行中",
  completed: "完成",
  failed: "失败",
  timeout: "超时",
  cancelled: "已取消",
};

function newId(): string {
  // randomUUID 只在 https 或 localhost 上存在。公网 http 用 getRandomValues。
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

function sessionId(): string {
  return readSessionId();
}

function taskBubble(task: TaskInfo): string {
  if (task.status === "completed") {
    const output = (task.output || "").trim() || "任务已完成。";
    if (task.lifecycle_status === "consultation") return output;
    return output.length > 280 ? `${output.slice(0, 279)}…` : output;
  }
  if (task.status === "timeout") return (task.error || "").trim() || "任务执行超时。";
  if (task.status === "failed") return (task.error || "").trim() || "任务失败。";
  if (task.status === "cancelled") return "任务已取消。";
  return `任务仍在${TASK_LABEL[task.status] || task.status}。`;
}

function loadEvents(): SuperEvent[] {
  if (typeof sessionStorage === "undefined") return [];
  try {
    const raw = sessionStorage.getItem(EVENTS_KEY);
    const parsed = raw ? (JSON.parse(raw) as SuperEvent[]) : [];
    return Array.isArray(parsed) ? parsed.slice(-40) : [];
  } catch {
    return [];
  }
}

function pairEvents(
  messages: Array<{
    id: string;
    role: "user" | "assistant";
    text: string;
    service?: string;
    href?: string;
    taskId?: string;
    taskStatus?: string;
  }>,
  sessionId = ""
): SuperEvent[] {
  const out: SuperEvent[] = [];
  const base = Date.now() - messages.length * 1000;
  for (let i = 0; i < messages.length; i += 1) {
    const msg = messages[i];
    if (msg.role !== "user") continue;
    const next = messages[i + 1];
    const reply = next && next.role === "assistant" ? next : undefined;
    const stamp = Number(String(msg.id).split("-")[0]);
    out.push({
      id: reply?.id || msg.id,
      at: Number.isFinite(stamp) && stamp > 1e11 ? stamp : base + i * 1000,
      request: msg.text,
      reply: reply?.text || "",
      source: "",
      sessionId,
      service: reply?.service,
      href: reply?.href,
      taskId: reply?.taskId,
      taskStatus: reply?.taskStatus,
    });
    if (reply) i += 1;
  }
  return out.slice(-40);
}

function loadThread(): ChatMessage[] {
  if (typeof sessionStorage === "undefined") return [];
  try {
    const raw = sessionStorage.getItem(THREAD_KEY);
    const parsed = raw ? (JSON.parse(raw) as ChatMessage[]) : [];
    return Array.isArray(parsed) ? parsed.slice(-20) : [];
  } catch {
    return [];
  }
}

export function SuperAiPage() {
  const [slug, setSlug] = useState("cyber");
  const [consoleHref, setConsoleHref] = useState(paths.root("cyber"));
  const [phase, setPhase] = useState<AvatarPhase>("idle");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [events, setEvents] = useState<SuperEvent[]>([]);
  const [selectedEventId, setSelectedEventId] = useState("");
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState<SuperAiPending | null>(null);
  const [confirmationId, setConfirmationId] = useState("");
  const [watching, setWatching] = useState<string[]>([]);
  const [lastHref, setLastHref] = useState("");
  const [mockMode, setMockMode] = useState(true);
  const [providerOpen, setProviderOpen] = useState(false);
  const [providerBase, setProviderBase] = useState("");
  const [providerModel, setProviderModel] = useState("");
  const [providerKey, setProviderKey] = useState("");
  const [providerKeySet, setProviderKeySet] = useState(false);
  const [providerHostedOn, setProviderHostedOn] = useState("");
  const [providerNote, setProviderNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [voiceHint, setVoiceHint] = useState("");
  const [inputMode, setInputMode] = useState<InputMode>("voice");
  const [endpointName, setEndpointName] = useState(MODE_LABEL.pc);
  const scroller = useRef<HTMLDivElement>(null);
  const recRef = useRef<SpeechRec | null>(null);
  const heardRef = useRef("");
  const holdingRef = useRef(false);
  const sessionGen = useRef(0);
  const currentSessionRef = useRef("");
  const taskSessionRef = useRef<Record<string, string>>({});

  useEffect(() => {
    const nextSlug = getLastWorkspaceSlug();
    setSlug(nextSlug);
    setConsoleHref(paths.console(nextSlug, storedEndpointMode() || undefined));
    const local = loadThread();
    const savedEvents = loadEvents();
    setMessages(local);
    const initialEvents = savedEvents.length ? savedEvents : pairEvents(local, sessionId());
    setEvents(initialEvents);
    if (initialEvents.length) setSelectedEventId(initialEvents[initialEvents.length - 1].id);
    try {
      const saved = sessionStorage.getItem(INPUT_MODE_KEY);
      if (saved === "text" || saved === "voice") setInputMode(saved);
    } catch {
      /* ignore */
    }
    const sid = sessionId();
    currentSessionRef.current = sid;
    const gen = sessionGen.current;
    api
      .superAiSession(sid)
      .then((row) => {
        if (sessionGen.current !== gen) return;
        const remote = (row.messages || [])
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({
            id: newId(),
            role: m.role as "user" | "assistant",
            text: m.text || "",
          }));
        if (remote.length) {
          const thread = remote.slice(-20);
          setMessages(thread);
        }
      })
      .catch(() => {
        /* 无持久会话时保留 sessionStorage */
      });
    api
      .health()
      .then(async (h) => {
        setMockMode(Boolean(h.mock_mode));
        const profile = (h.deploy_profile || "").trim().toLowerCase();
        const picked = storedEndpointMode();
        let name = MODE_LABEL.pc;
        if (profile === "cloud" || picked === "cloud") name = CLOUD_TERMINAL_LABEL;
        else if (picked === "hardware") name = MODE_LABEL.hardware;
        else if (picked === "voice") name = MODE_LABEL.voice;
        try {
          const link = await api.fleetLink();
          if (link.local_cloud) name = CLOUD_TERMINAL_LABEL;
        } catch (err) {
          console.warn("super_ai endpoint", err);
        }
        setEndpointName(name);
        console.info("super_ai endpoint", JSON.stringify({ profile, mode: picked, name }));
      })
      .catch(() => setMockMode(true));
    api
      .superAiProvider()
      .then((row) => {
        setProviderBase(row.base_url || "");
        setProviderModel(row.model || "");
        setProviderKeySet(Boolean(row.api_key_set));
        setProviderHostedOn(row.hosted_on || "");
        if (row.hosted_on === "cloud") setProviderNote("模型在云端设置");
      })
      .catch((err) => {
        console.warn("super_ai provider", err);
      });
  }, []);

  useEffect(() => {
    try {
      sessionStorage.setItem(INPUT_MODE_KEY, inputMode);
    } catch {
      /* ignore */
    }
  }, [inputMode]);

  const eventsHydrated = useRef(false);
  useEffect(() => {
    if (!eventsHydrated.current) {
      eventsHydrated.current = true;
      if (events.length === 0) return;
    }
    sessionStorage.setItem(EVENTS_KEY, JSON.stringify(events.slice(-40)));
  }, [events]);

  useEffect(() => {
    let stop = false;
    const load = async () => {
      try {
        const rows = await api.superAiTurns();
        if (stop) return;
        console.info("super_ai turns", JSON.stringify({ count: rows.length }));
        setEvents((prev) => {
          const remote: SuperEvent[] = rows.map((row) => ({
            id: row.id,
            at: row.at,
            request: row.request,
            reply: row.reply,
            source: row.source,
            sessionId: row.session_id,
            service: row.service || undefined,
            href: row.href || undefined,
            taskId: row.task_id || undefined,
            taskStatus: row.task_status || undefined,
          }));
          const ids = new Set(remote.map((item) => item.id));
          const extra = prev.filter((item) => item.id && !ids.has(item.id));
          return [...remote, ...extra].sort((a, b) => a.at - b.at).slice(-40);
        });
        setSelectedEventId((current) => current || (rows.length ? rows[rows.length - 1].id : ""));
      } catch (err) {
        console.warn("super_ai turns", err);
      }
    };
    void load();
    const timer = window.setInterval(() => {
      void load();
    }, 5000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    sessionStorage.setItem(THREAD_KEY, JSON.stringify(messages.slice(-20)));
    if (inputMode === "text") {
      scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
    }
  }, [messages, inputMode]);

  function speak(text: string) {
    const synth = window.speechSynthesis;
    if (!synth) {
      setPhase("speaking");
      window.setTimeout(() => setPhase("idle"), 1600);
      return;
    }
    synth.cancel();
    const utter = new SpeechSynthesisUtterance(text.replace(/\n/g, "。"));
    utter.lang = "zh-CN";
    utter.onstart = () => setPhase("speaking");
    utter.onend = () => setPhase("idle");
    utter.onerror = () => setPhase("idle");
    synth.speak(utter);
  }

  async function send(text: string, fromVoice = false) {
    const content = text.trim();
    if (!content || busy) return;
    window.speechSynthesis?.cancel();
    setDraft("");
    setBusy(true);
    setPhase("thinking");
    setVoiceHint("");
    const userMsg: ChatMessage = {
      id: `${Date.now()}-u`,
      role: "user",
      text: content,
    };
    setMessages((prev) => [...prev, userMsg]);
    try {
      const res = await api.superAiTurn({
        text: content,
        workspace_slug: slug,
        pending,
        last_href: lastHref,
        session_id: sessionId(),
        confirmation_id: content === "确认" ? confirmationId : "",
      });
      console.info(
        "super_ai turn",
        JSON.stringify({
          run_id: res.run_id,
          intent: res.intent,
          service: res.service,
        })
      );
      pushReply(res);
      const sid = sessionId();
      currentSessionRef.current = sid;
      if (res.task_id) taskSessionRef.current[res.task_id] = sid;
      const event: SuperEvent = {
        id: res.run_id,
        at: Date.now(),
        request: content,
        reply: res.reply,
        source: endpointName,
        sessionId: sid,
        service: res.service,
        href: res.href,
        taskId: res.task_id || undefined,
        taskStatus: res.task_status || undefined,
      };
      setEvents((prev) => [...prev, event].slice(-40));
      setSelectedEventId(res.run_id);
      console.info(
        "super_ai event",
        JSON.stringify({ run_id: res.run_id, service: res.service, intent: res.intent })
      );
      if (fromVoice) speak(res.reply);
      else {
        setPhase("speaking");
        window.setTimeout(() => setPhase("idle"), Math.min(2200, 600 + res.reply.length * 28));
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "请求失败";
      const failId = `${Date.now()}-e`;
      setMessages((prev) => [
        ...prev,
        { id: failId, role: "assistant", text: message },
      ]);
      setEvents((prev) =>
        [
          ...prev,
          {
            id: failId,
            at: Date.now(),
            request: content,
            reply: message,
            source: endpointName,
            sessionId: sessionId(),
          },
        ].slice(-40)
      );
      setSelectedEventId(failId);
      console.warn("super_ai event failed", message);
      setPhase("idle");
    } finally {
      setBusy(false);
    }
  }

  function pushReply(res: SuperAiTurnResponse) {
    setPending(res.pending);
    setConfirmationId(res.confirmation_id || "");
    if (res.href) setLastHref(res.href);
    setMessages((prev) => [
      ...prev,
      {
        id: res.run_id,
        role: "assistant",
        text: res.reply,
        service: res.service,
        href: res.href,
        taskId: res.task_id || undefined,
        taskStatus: res.task_status || undefined,
      },
    ]);
    const taskId = res.task_id;
    if (taskId) {
      setWatching((prev) => {
        if (["completed", "failed", "cancelled", "timeout"].includes(res.task_status || "")) {
          return prev.filter((id) => id !== taskId);
        }
        return prev.includes(taskId) ? prev : [...prev, taskId];
      });
    }
  }

  useEffect(() => {
    if (watching.length === 0) return;
    let stop = false;
    const tick = async () => {
      for (const id of watching) {
        try {
          const task = await api.task(id);
          if (stop) return;
          console.info(
            "super_ai task",
            JSON.stringify({ task_id: task.id, status: task.status })
          );
          const taskSession = taskSessionRef.current[task.id] || "";
          if (!taskSession || taskSession === currentSessionRef.current) {
            setMessages((prev) => {
              const marker = `status-${task.id}-${task.status}`;
              if (prev.some((item) => item.id === marker)) return prev;
              return [
                ...prev,
                {
                  id: marker,
                  role: "assistant" as const,
                  text: taskBubble(task),
                  service: "tasks",
                  href: paths.workspace(slug).taskDetail(task.id),
                  taskId: task.id,
                  taskStatus: task.status,
                },
              ];
            });
          }
          setEvents((prev) =>
            prev.map((ev) =>
              ev.taskId === task.id
                ? {
                    ...ev,
                    taskStatus: task.status,
                    href: paths.workspace(slug).taskDetail(task.id),
                    followup: taskBubble(task),
                  }
                : ev
            )
          );
          if (["completed", "failed", "cancelled", "timeout"].includes(task.status)) {
            setWatching((prev) => prev.filter((item) => item !== id));
          }
        } catch (err) {
          console.warn("super_ai task poll", id, err);
        }
      }
    };
    void tick();
    const timer = window.setInterval(() => {
      void tick();
    }, 2000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [watching, slug]);

  async function saveProvider() {
    try {
      const body: { base_url: string; model: string; api_key?: string } = {
        base_url: providerBase.trim(),
        model: providerModel.trim(),
      };
      if (providerKey.trim()) body.api_key = providerKey.trim();
      const saved = await api.superAiProviderUpdate(body);
      setProviderBase(saved.base_url || "");
      setProviderModel(saved.model || "");
      setProviderKey("");
      setProviderKeySet(Boolean(saved.api_key_set));
      setProviderNote("已保存");
      console.info(
        "super_ai provider",
        JSON.stringify({ model: saved.model, key_set: saved.api_key_set })
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "保存失败";
      setProviderNote(message);
      console.warn("super_ai provider save", err);
    }
  }

  function speechCtor(): SpeechCtor | null {
    const w = window as Window & {
      SpeechRecognition?: SpeechCtor;
      webkitSpeechRecognition?: SpeechCtor;
    };
    return w.SpeechRecognition || w.webkitSpeechRecognition || null;
  }

  function holdStart() {
    if (busy || holdingRef.current) return;
    holdingRef.current = true;
    heardRef.current = "";
    setPhase("listening");
    if (mockMode || !speechCtor()) {
      setVoiceHint(mockMode ? "Mock：松手后发送示例语句" : "当前浏览器不能识别语音，松手后改用示例语句");
      return;
    }
    const rec = new (speechCtor() as SpeechCtor)();
    rec.lang = "zh-CN";
    rec.interimResults = false;
    rec.onresult = (ev) => {
      heardRef.current = ev.results[0]?.[0]?.transcript || "";
    };
    rec.onerror = () => {
      heardRef.current = "";
    };
    recRef.current = rec;
    try {
      rec.start();
    } catch {
      setVoiceHint("麦克风没有打开，请改用文字。");
    }
  }

  function holdEnd() {
    if (!holdingRef.current) return;
    holdingRef.current = false;
    if (busy) return;
    const rec = recRef.current;
    recRef.current = null;
    if (mockMode || !rec) {
      setPhase("thinking");
      void send(MOCK_UTTERANCE, true);
      return;
    }
    rec.onend = () => {
      const heard = heardRef.current.trim();
      if (!heard) {
        setPhase("idle");
        setVoiceHint("没有听清，请再说一次或改用文字。");
        return;
      }
      void send(heard, true);
    };
    try {
      rec.stop();
    } catch {
      setPhase("idle");
    }
  }

  const shown = messages.length
    ? messages
    : [{ id: "greet", role: "assistant" as const, text: GREETING }];
  const lastAssistant =
    [...messages].reverse().find((m) => m.role === "assistant")?.text ||
    (messages.length === 0 ? GREETING : "");

  function switchMode(next: InputMode) {
    setInputMode(next);
    setVoiceHint("");
    if (next === "voice") {
      window.speechSynthesis?.cancel();
      setPhase("idle");
    }
  }

  function startNewConversation() {
    if (busy) return;
    window.speechSynthesis?.cancel();
    sessionGen.current += 1;
    const sid = startNewSession();
    currentSessionRef.current = sid;
    setMessages([]);
    setDraft("");
    setPending(null);
    setConfirmationId("");
    setLastHref("");
    setSelectedEventId("");
    setVoiceHint("");
    setPhase("idle");
    console.info("super_ai new conversation", JSON.stringify({ session_id: sid }));
  }

  const modeToggle = (
    <div className="flex rounded-lg border border-slate-700 p-0.5 text-sm">
      <button
        type="button"
        onClick={() => switchMode("voice")}
        className={`rounded-md px-3 py-1.5 ${
          inputMode === "voice"
            ? "bg-indigo-600 text-white"
            : "text-slate-400 hover:text-slate-200"
        }`}
      >
        语音
      </button>
      <button
        type="button"
        onClick={() => switchMode("text")}
        className={`rounded-md px-3 py-1.5 ${
          inputMode === "text"
            ? "bg-indigo-600 text-white"
            : "text-slate-400 hover:text-slate-200"
        }`}
      >
        文字
      </button>
    </div>
  );

  const holdProps = {
    onPointerDown: (e: ReactPointerEvent<HTMLButtonElement>) => {
      e.preventDefault();
      e.currentTarget.setPointerCapture(e.pointerId);
      holdStart();
    },
    onPointerUp: holdEnd,
    onPointerCancel: holdEnd,
  };

  return (
    <div className="flex h-svh flex-col bg-slate-950">
      <header className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-800 px-4 py-3 sm:px-5">
        <div className="min-w-0">
          <p className="text-xs tracking-widest text-indigo-300/80">AGENTCENTER</p>
          <h1 className="text-lg font-semibold">超级AI</h1>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          {modeToggle}
          <Link
            href="/bind"
            className="hidden rounded-lg border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800 sm:inline-block"
          >
            绑定终端
          </Link>
          <button
            type="button"
            onClick={() => setProviderOpen((open) => !open)}
            className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800"
          >
            模型
          </button>
          <Link
            href={consoleHref}
            className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800"
          >
            控制台
          </Link>
        </div>
      </header>
      {inputMode === "voice" ? <OverviewStrip /> : null}
      {providerOpen && providerHostedOn === "cloud" ? (
        <p className="border-b border-slate-800 px-5 py-3 text-sm text-slate-400">
          本机超级AI 已对接云端，模型请在云端控制台设置。
        </p>
      ) : null}
      {providerOpen && providerHostedOn !== "cloud" ? (
        <form
          className="flex flex-wrap items-end gap-2 border-b border-slate-800 px-5 py-3 text-sm"
          onSubmit={(e) => {
            e.preventDefault();
            void saveProvider();
          }}
        >
          <label className="flex min-w-52 flex-1 flex-col gap-1 text-xs text-slate-400">
            Host
            <input
              value={providerBase}
              onChange={(e) => setProviderBase(e.target.value)}
              placeholder="https://api.example.com/v1"
              className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-slate-100"
            />
          </label>
          <label className="flex w-40 flex-col gap-1 text-xs text-slate-400">
            模型
            <input
              value={providerModel}
              onChange={(e) => setProviderModel(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-slate-100"
            />
          </label>
          <label className="flex w-44 flex-col gap-1 text-xs text-slate-400">
            Key
            <input
              type="password"
              value={providerKey}
              onChange={(e) => setProviderKey(e.target.value)}
              placeholder={providerKeySet ? "已设置，留空不改" : "本地服务可留空"}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-slate-100"
            />
          </label>
          <button type="submit" className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm">
            保存
          </button>
          {providerNote ? <span className="pb-1 text-xs text-slate-400">{providerNote}</span> : null}
        </form>
      ) : null}

      {inputMode === "voice" ? (
        <section className="flex min-h-0 flex-1 flex-col items-center justify-center px-5 pb-8 pt-4">
          <Avatar phase={phase} size="hero" />
          <p className="mt-6 max-w-md text-center text-sm leading-relaxed text-slate-300">
            {busy
              ? "处理中…"
              : phase === "listening"
                ? "松手结束录音"
                : lastAssistant.length > 160
                  ? `${lastAssistant.slice(0, 159)}…`
                  : lastAssistant}
          </p>
          {pending ? (
            <div className="mt-4 flex max-w-md items-center gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
              <span className="truncate">待确认：{pending.prompt}</span>
              <button type="button" onClick={() => void send("确认", true)} className="underline">
                确认
              </button>
              <button type="button" onClick={() => void send("取消", true)} className="underline">
                取消
              </button>
            </div>
          ) : null}
          <button
            type="button"
            aria-label="按住说话"
            disabled={busy}
            {...holdProps}
            className={`mt-8 flex h-24 w-24 touch-none select-none items-center justify-center rounded-full text-sm font-medium shadow-lg transition disabled:opacity-40 ${
              phase === "listening"
                ? "scale-105 bg-rose-600 text-white ring-8 ring-rose-400/30"
                : "bg-indigo-600 text-white hover:bg-indigo-500"
            }`}
          >
            {phase === "listening" ? "松开" : "按住说"}
          </button>
          <button
            type="button"
            onClick={startNewConversation}
            disabled={busy}
            className="mt-4 rounded-lg border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800 disabled:opacity-40"
          >
            新对话
          </button>
          {voiceHint ? (
            <p className="mt-4 text-center text-xs text-slate-500">{voiceHint}</p>
          ) : (
            <p className="mt-4 text-center text-xs text-slate-500">
              默认语音对话 · 需要打字时点右上角「文字」
            </p>
          )}
          {messages.length === 0 ? (
            <div className="mt-6 flex max-w-lg flex-wrap justify-center gap-2">
              {CHIPS.map((chip) => (
                <button
                  key={chip}
                  type="button"
                  onClick={() => void send(chip, true)}
                  className="rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-400 hover:bg-slate-800"
                >
                  {chip}
                </button>
              ))}
            </div>
          ) : null}
        </section>
      ) : (
        <TextBoard
          phase={phase}
          shown={shown}
          messagesEmpty={messages.length === 0}
          draft={draft}
          onDraft={setDraft}
          onSend={(text) => void send(text)}
          onNewConversation={startNewConversation}
          busy={busy}
          pending={pending}
          voiceHint={voiceHint}
          holdProps={holdProps}
          chips={CHIPS}
          events={events}
          selectedEventId={selectedEventId}
          onSelectEvent={setSelectedEventId}
          scrollerRef={scroller}
          endpointName={endpointName}
        />
      )}
    </div>
  );
}
