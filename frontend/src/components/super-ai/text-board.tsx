"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, type PointerEvent as ReactPointerEvent, type RefObject } from "react";
import { Avatar, type AvatarPhase } from "@/components/super-ai/avatar";
import { api } from "@/lib/api";
import type { SuperAiPending } from "@/lib/api";
import { groupEvents, type SuperEvent } from "@/components/super-ai/event-groups";

export type { SuperEvent };

const SERVICE_LABEL: Record<string, string> = {
  tasks: "任务",
  knowledge: "知识库",
  skills: "技能",
  outputs: "输出物",
  system: "系统",
  fleet: "多端",
  navigate: "打开页面",
  chat: "对话",
};

const TASK_LABEL: Record<string, string> = {
  queued: "排队",
  running: "执行中",
  completed: "完成",
  failed: "失败",
  cancelled: "已取消",
};

const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

interface OverviewData {
  attention: Array<{ id: string; summary: string }>;
  health: {
    ok: boolean;
    issues: string[];
    detail?: { slots?: { active: number; capacity: number } };
  };
  recent: Array<{ id: string; title: string; status: string; updated_at?: string }>;
}

interface HoldProps {
  onPointerDown: (e: ReactPointerEvent<HTMLButtonElement>) => void;
  onPointerUp: () => void;
  onPointerCancel: () => void;
}

function dayKey(ts: number): string {
  const d = new Date(ts);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

function when(ts: number): string {
  return new Date(ts).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function eventSource(ev: SuperEvent, endpointName: string): string {
  const raw = (ev.source || "").trim();
  if (!raw || raw === "文字" || raw === "语音") return endpointName || "本地PC";
  return raw;
}

function eventSummary(ev: SuperEvent): string {
  const request = (ev.request || "").replace(/\s+/g, " ").trim();
  const reply = (ev.reply || "").replace(/\s+/g, " ").trim();
  if (request && reply) return request.length > 42 ? `${request.slice(0, 41)}…` : request;
  return request || reply || "空会话";
}

function whenRange(start: number, end: number): string {
  if (end - start < 60_000) return when(end);
  const a = new Date(start);
  const b = new Date(end);
  const sameDay =
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  if (!sameDay) return `${when(start)} – ${when(end)}`;
  const endClock = b.toLocaleString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  return `${when(start)} – ${endClock}`;
}

function monthCells(year: number, month: number): Array<number | null> {
  const first = new Date(year, month, 1).getDay();
  const count = new Date(year, month + 1, 0).getDate();
  const cells: Array<number | null> = Array(first).fill(null);
  for (let day = 1; day <= count; day += 1) cells.push(day);
  while (cells.length % 7) cells.push(null);
  return cells;
}

export function TextBoard({
  phase,
  shown,
  messagesEmpty,
  draft,
  onDraft,
  onSend,
  onNewConversation,
  busy,
  pending,
  voiceHint,
  holdProps,
  chips,
  events,
  selectedEventId,
  onSelectEvent,
  scrollerRef,
  endpointName,
}: {
  phase: AvatarPhase;
  shown: Array<{
    id: string;
    role: "user" | "assistant";
    text: string;
    service?: string;
    href?: string;
  }>;
  messagesEmpty: boolean;
  draft: string;
  onDraft: (value: string) => void;
  onSend: (text: string) => void;
  onNewConversation: () => void;
  busy: boolean;
  pending: SuperAiPending | null;
  voiceHint: string;
  holdProps: HoldProps;
  chips: string[];
  events: SuperEvent[];
  selectedEventId: string;
  onSelectEvent: (id: string) => void;
  scrollerRef: RefObject<HTMLDivElement | null>;
  endpointName: string;
}) {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const now = new Date();
  const [cursor, setCursor] = useState({ year: now.getFullYear(), month: now.getMonth() });
  const [dayFilter, setDayFilter] = useState<string>("");

  useEffect(() => {
    let stop = false;
    const load = () => {
      api
        .superagentOverview()
        .then((row) => {
          if (!stop) setOverview(row as unknown as OverviewData);
        })
        .catch((err) => {
          console.warn("super_ai board overview", err);
        });
    };
    load();
    const timer = window.setInterval(load, 20000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, []);

  const activeDays = useMemo(() => {
    const set = new Set<string>();
    for (const ev of events) set.add(dayKey(ev.at));
    return set;
  }, [events]);

  const groups = useMemo(() => {
    const visible = dayFilter ? events.filter((ev) => dayKey(ev.at) === dayFilter) : events;
    return groupEvents(visible);
  }, [events, dayFilter]);
  const selectedGroup =
    groups.find((group) => group.turns.some((ev) => ev.id === selectedEventId)) ||
    groups[groups.length - 1] ||
    null;

  const todayKey = dayKey(Date.now());
  const slots = overview?.health.detail?.slots;
  const todayCount = events.filter((ev) => dayKey(ev.at) === todayKey).length;
  const cells = monthCells(cursor.year, cursor.month);

  function pickDay(key: string) {
    const next = dayFilter === key ? "" : key;
    setDayFilter(next);
    if (!next) return;
    const match = [...events].reverse().find((ev) => dayKey(ev.at) === next);
    if (match) onSelectEvent(match.id);
    console.info("super_ai calendar", JSON.stringify({ day: next || "all", hit: Boolean(match) }));
  }

  const metrics = [
    { label: "今日请求", value: String(todayCount) },
    { label: "累计请求", value: String(events.length) },
    {
      label: "执行槽位",
      value: slots ? `${slots.active}/${slots.capacity}` : "—",
    },
    {
      label: "待办",
      value: overview ? String(overview.attention.length) : "—",
    },
    {
      label: "系统",
      value: overview ? (overview.health.ok ? "正常" : "异常") : "—",
    },
    {
      label: "近期",
      value: overview ? String(overview.recent.length) : "—",
    },
  ];

  return (
    <section className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto lg:grid-cols-[16rem_minmax(0,1fr)_20rem] lg:grid-rows-[minmax(0,1fr)] lg:overflow-hidden">
      <aside className="flex min-h-0 flex-col border-b border-slate-800 lg:h-full lg:border-b-0 lg:border-r">
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          <p className="text-[11px] tracking-[0.18em] text-slate-500">数据表现</p>
          <div className="mt-3 grid grid-cols-2 gap-2">
            {metrics.map((item) => (
              <div key={item.label} className="rounded-xl border border-slate-800 bg-slate-900/70 px-3 py-2.5">
                <p className="text-[11px] text-slate-500">{item.label}</p>
                <p className="mt-1 truncate text-xl font-semibold tabular-nums text-slate-100">{item.value}</p>
              </div>
            ))}
          </div>
          {overview?.recent[0] ? (
            <p className="mt-3 line-clamp-2 text-xs leading-relaxed text-slate-400">
              最近：{overview.recent[0].title || overview.recent[0].id}
            </p>
          ) : null}
          {!overview?.health.ok && overview?.health.issues?.length ? (
            <p className="mt-2 text-xs text-rose-300">{overview.health.issues.join("、")}</p>
          ) : null}
        </div>
        <div className="shrink-0 border-t border-slate-800 px-4 py-3">
          <div className="mb-2 flex items-center justify-between">
            <p className="text-xs text-slate-300">
              {cursor.year}年{cursor.month + 1}月
            </p>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => {
                  const date = new Date();
                  setCursor({ year: date.getFullYear(), month: date.getMonth() });
                  setDayFilter(todayKey);
                  const match = [...events].reverse().find((ev) => dayKey(ev.at) === todayKey);
                  if (match) onSelectEvent(match.id);
                }}
                className="rounded-md px-2 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              >
                今天
              </button>
              <button
                type="button"
                aria-label="上个月"
                onClick={() =>
                  setCursor((cur) =>
                    cur.month === 0
                      ? { year: cur.year - 1, month: 11 }
                      : { year: cur.year, month: cur.month - 1 }
                  )
                }
                className="rounded-md px-1.5 text-slate-500 hover:bg-slate-800 hover:text-slate-200"
              >
                ‹
              </button>
              <button
                type="button"
                aria-label="下个月"
                onClick={() =>
                  setCursor((cur) =>
                    cur.month === 11
                      ? { year: cur.year + 1, month: 0 }
                      : { year: cur.year, month: cur.month + 1 }
                  )
                }
                className="rounded-md px-1.5 text-slate-500 hover:bg-slate-800 hover:text-slate-200"
              >
                ›
              </button>
            </div>
          </div>
          <div className="grid grid-cols-7 gap-y-1 text-center text-[11px] text-slate-500">
            {WEEKDAYS.map((label) => (
              <span key={label}>{label}</span>
            ))}
            {cells.map((day, index) => {
              if (!day) return <span key={`e-${index}`} />;
              const key = `${cursor.year}-${cursor.month}-${day}`;
              const active = activeDays.has(key);
              const isToday = key === todayKey;
              const picked = key === dayFilter;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => pickDay(key)}
                  className={`mx-auto flex h-7 w-7 items-center justify-center rounded-full ${
                    picked
                      ? "bg-indigo-600 text-white"
                      : isToday
                        ? "ring-1 ring-indigo-400 text-indigo-200"
                        : active
                          ? "bg-indigo-500/20 text-indigo-100"
                          : "text-slate-400 hover:bg-slate-800"
                  }`}
                >
                  {day}
                </button>
              );
            })}
          </div>
        </div>
      </aside>

      <div className="relative flex min-h-[24rem] min-w-0 flex-col lg:h-full lg:min-h-0">
        <div className="pointer-events-none absolute inset-0 z-0 flex items-center justify-center">
          <Avatar phase={phase} size="stage" />
        </div>
        <div className="relative z-10 min-h-0 flex-1">
          <div ref={scrollerRef} className="absolute inset-x-0 bottom-0 max-h-[34%] space-y-3 overflow-y-auto px-4 pb-3 sm:px-6">
          {shown.map((msg) => (
            <div key={msg.id} className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}>
              <div
                className={`max-w-[min(36rem,88%)] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                  msg.role === "user" ? "bg-indigo-600 text-white" : "bg-slate-900 text-slate-200"
                }`}
              >
                {msg.service ? (
                  <p className="mb-1 text-xs text-indigo-300">{SERVICE_LABEL[msg.service] || msg.service}</p>
                ) : null}
                <p className="whitespace-pre-wrap">{msg.text}</p>
                {msg.href ? (
                  <Link href={msg.href} className="mt-2 inline-block text-indigo-300 underline">
                    打开
                  </Link>
                ) : null}
              </div>
            </div>
          ))}
          </div>
        </div>
        {messagesEmpty ? (
          <div className="flex flex-wrap gap-2 px-4 pb-2 sm:px-6">
            {chips.map((chip) => (
              <button
                key={chip}
                type="button"
                onClick={() => onSend(chip)}
                className="rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:bg-slate-800"
              >
                {chip}
              </button>
            ))}
          </div>
        ) : null}
        {pending ? (
          <div className="mx-4 mb-2 flex items-center justify-between gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100 sm:mx-6">
            <span className="truncate">待确认：{pending.prompt}</span>
            <span className="flex shrink-0 gap-2">
              <button type="button" onClick={() => onSend("确认")} className="underline">
                确认
              </button>
              <button type="button" onClick={() => onSend("取消")} className="underline">
                取消
              </button>
            </span>
          </div>
        ) : null}
        <form
          className="border-t border-slate-800 p-4"
          onSubmit={(e) => {
            e.preventDefault();
            onSend(draft);
          }}
        >
          <div className="flex flex-wrap items-end gap-2">
            <textarea
              value={draft}
              onChange={(e) => onDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  onSend(draft);
                }
              }}
              rows={2}
              placeholder="输入文字…"
              className="min-h-14 min-w-[12rem] flex-1 resize-none rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-sm outline-none focus:border-indigo-500"
            />
            <button
              type="button"
              onClick={onNewConversation}
              disabled={busy}
              className="h-14 rounded-xl border border-slate-700 px-4 text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-40"
            >
              新对话
            </button>
            <button
              type="button"
              aria-label="按住说话"
              {...holdProps}
              className={`h-14 rounded-xl px-4 text-sm ${
                phase === "listening" ? "bg-rose-600 text-white" : "bg-slate-800 text-slate-200 hover:bg-slate-700"
              }`}
            >
              按住说
            </button>
            <button
              type="submit"
              disabled={busy || !draft.trim()}
              className="h-14 rounded-xl bg-indigo-600 px-4 text-sm font-medium disabled:opacity-40"
            >
              发送
            </button>
          </div>
          {voiceHint ? <p className="mt-2 text-xs text-slate-500">{voiceHint}</p> : null}
        </form>
      </div>

      <aside className="flex min-h-[28rem] flex-col border-t border-slate-800 lg:h-full lg:min-h-0 lg:border-l lg:border-t-0">
        <div className="flex min-h-0 flex-1 flex-col border-b border-slate-800">
          <div className="flex items-center justify-between px-4 py-3">
            <p className="text-[11px] tracking-[0.18em] text-slate-500">事件</p>
            {dayFilter ? (
              <button
                type="button"
                onClick={() => setDayFilter("")}
                className="text-[11px] text-slate-400 hover:text-slate-200"
              >
                全部
              </button>
            ) : (
              <span className="text-[11px] text-slate-600">{groups.length}</span>
            )}
          </div>
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto px-3 pb-3">
            {groups.length === 0 ? (
              <p className="px-1 text-xs leading-relaxed text-slate-500">
                {dayFilter ? "这一天没有会话。" : "还没有完整会话。发出对话后会记在这里。"}
              </p>
            ) : (
              [...groups].reverse().map((group) => {
                const active = selectedGroup?.id === group.id;
                const opener = group.turns[0];
                return (
                  <button
                    key={opener.id}
                    type="button"
                    onClick={() => {
                      onSelectEvent(group.id);
                      console.info(
                        "super_ai event open",
                        JSON.stringify({
                          id: group.id,
                          session_id: opener.sessionId || "",
                          source: eventSource(opener, endpointName),
                          turns: group.turns.length,
                        })
                      );
                    }}
                    className={`block w-full rounded-xl border px-3 py-3 text-left ${
                      active
                        ? "border-indigo-500/60 bg-slate-800"
                        : "border-slate-800 bg-slate-900/70 hover:border-slate-700"
                    }`}
                  >
                    <span className="flex items-center justify-between gap-3 text-xs">
                      <span className="text-slate-500">来自</span>
                      <span className="truncate text-indigo-200">{eventSource(opener, endpointName)}</span>
                    </span>
                    <span className="mt-1.5 flex items-center justify-between gap-3 text-xs">
                      <span className="text-slate-500">时间</span>
                      <span className="text-slate-300">{whenRange(group.startedAt, group.at)}</span>
                    </span>
                    <span className="mt-2 block text-[11px] text-slate-500">概要</span>
                    <span className="mt-0.5 line-clamp-2 block text-sm leading-snug text-slate-100">
                      {eventSummary(opener)}
                    </span>
                    {group.turns.length > 1 ? (
                      <span className="mt-2 block text-[11px] text-slate-400">{group.turns.length} 轮</span>
                    ) : null}
                    {opener.sessionId ? (
                      <span className="mt-2 block truncate text-[10px] text-slate-600">
                        会话 {opener.sessionId}
                      </span>
                    ) : null}
                  </button>
                );
              })
            )}
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          <p className="text-[11px] tracking-[0.18em] text-slate-500">事件详情</p>
          {selectedGroup ? (
            <div className="mt-3 space-y-3 text-sm leading-relaxed">
              <p className="text-xs text-slate-400">
                {eventSource(selectedGroup.turns[0], endpointName)} ·{" "}
                {whenRange(selectedGroup.startedAt, selectedGroup.at)}
              </p>
              {selectedGroup.turns[0].sessionId ? (
                <p className="break-all text-[11px] text-slate-600">
                  会话 {selectedGroup.turns[0].sessionId}
                </p>
              ) : null}
              {selectedGroup.turns.length > 1 ? (
                <p className="text-[11px] text-slate-500">{selectedGroup.turns.length} 轮</p>
              ) : null}
              {selectedGroup.turns.map((turn, index) => (
                <div
                  key={turn.id}
                  className={index > 0 ? "space-y-3 border-t border-slate-800 pt-3" : "space-y-3"}
                >
                  {selectedGroup.turns.length > 1 ? (
                    <p className="text-[11px] text-slate-500">
                      第 {index + 1} 轮 · {when(turn.at)}
                    </p>
                  ) : null}
                  <div>
                    <p className="text-[11px] text-slate-500">请求</p>
                    <p className="mt-1 whitespace-pre-wrap text-slate-100">{turn.request}</p>
                  </div>
                  <div>
                    <p className="text-[11px] text-slate-500">回复</p>
                    <p className="mt-1 whitespace-pre-wrap text-slate-300">{turn.reply || "等待回复"}</p>
                  </div>
                  {turn.followup ? (
                    <div>
                      <p className="text-[11px] text-slate-500">后续</p>
                      <p className="mt-1 whitespace-pre-wrap text-slate-300">{turn.followup}</p>
                    </div>
                  ) : null}
                  {turn.taskStatus ? (
                    <p className="text-xs text-slate-400">
                      任务 {TASK_LABEL[turn.taskStatus] || turn.taskStatus}
                    </p>
                  ) : null}
                  {turn.href ? (
                    <Link href={turn.href} className="inline-block text-indigo-300 underline">
                      打开
                    </Link>
                  ) : null}
                </div>
              ))}
            </div>
          ) : (
            <p className="mt-3 text-xs text-slate-500">选中上方一条事件，查看这段对话。</p>
          )}
        </div>
      </aside>
    </section>
  );
}
