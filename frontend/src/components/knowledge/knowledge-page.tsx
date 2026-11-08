"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import type { KnowledgeHit } from "@/lib/types";
import {
  useWorkspace,
  useWorkspacePaths,
} from "@/lib/context/workspace-context";
import { PageHeader } from "@/components/layout/page-header";
import { EmptyState } from "@/components/ui/empty-state";
import { KnowledgeDetailDrawer } from "@/components/knowledge/knowledge-detail-drawer";
import { ContentPathEditor } from "@/components/settings/content-path-editor";
import { useTerminal } from "@/lib/context/terminal-context";

const LAYER_OPTIONS: { value: string; label: string }[] = [
  { value: "L2,L3,L1", label: "三层（默认）" },
  { value: "L2", label: "L2 判断与做法" },
  { value: "L3", label: "L3 实例与事实" },
  { value: "L1", label: "L1 本体" },
  { value: "notes", label: "notes 日志" },
];

const EMPTY_HITS: KnowledgeHit[] = [];

export function KnowledgePage({
  initialHits = EMPTY_HITS,
}: {
  initialHits?: KnowledgeHit[];
}) {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<"hybrid" | "keyword" | "vector">("hybrid");
  const [runtime, setRuntime] = useState<"all" | "openclaw" | "hermes">("all");
  const [layer, setLayer] = useState(LAYER_OPTIONS[0].value);
  const [hits, setHits] = useState<KnowledgeHit[]>(initialHits);
  const [searching, setSearching] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [provider, setProvider] = useState("");
  const [place, setPlace] = useState("");
  const [msg, setMsg] = useState(
    initialHits.length ? `最近 ${initialHits.length} 条卡片` : ""
  );
  const [preview, setPreview] = useState("");
  const [selected, setSelected] = useState<KnowledgeHit | null>(null);
  const router = useRouter();
  const wp = useWorkspacePaths();
  const { workspaceId } = useWorkspace();
  const { mode: endpointMode } = useTerminal();

  const listRecent = useCallback(async () => {
    setSearching(true);
    setPreview("");
    setLoadError("");
    try {
      const res = await api.knowledgeList({
        limit: 50,
        layer,
        runtime: runtime === "all" ? undefined : runtime,
      });
      setHits(res);
      setMsg(res.length ? `最近 ${res.length} 条` : "暂无知识条目，可点「从任务与会话蒸馏」");
      console.info("[knowledge] list count=%d layer=%s", res.length, layer);
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      console.error("[knowledge] list failed", err);
      setLoadError(`加载失败: ${detail}`);
      setMsg("加载知识库失败");
      setHits((prev) => (prev.length ? prev : EMPTY_HITS));
    } finally {
      setSearching(false);
    }
  }, [layer, runtime]);

  useEffect(() => {
    api
      .knowledgeStatus()
      .then((s) => {
        const emb = s.embedding || {};
        setProvider(`${emb.provider || "hash"} / ${emb.model || "—"}`);
        const located =
          s.home === "cloud"
            ? "集中在这台云端"
            : s.sync === "linked"
              ? "与云端双向同步"
              : "本机副本，连上云端后同步";
        setPlace(located);
        console.info("[knowledge] home=%s sync=%s", s.home || "-", s.sync || "-");
      })
      .catch(console.error);
  }, []);

  useEffect(() => {
    void listRecent();
  }, [listRecent]);

  const search = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!q.trim()) {
      await listRecent();
      return;
    }
    setSearching(true);
    setMsg("");
    setPreview("");
    try {
      const res = await api.knowledgeSearch(q.trim(), {
        limit: 30,
        mode,
        runtime: runtime === "all" ? undefined : runtime,
        layer,
        workspaceId: workspaceId || undefined,
        includeArchive: layer === "notes",
      });
      setHits(res);
      setMsg(res.length ? `命中 ${res.length}` : "无结果");
    } catch (err) {
      console.error(err);
      setMsg("检索失败");
      setHits([]);
    } finally {
      setSearching(false);
    }
  };

  const backfill = async () => {
    setMsg("正在从任务和会话蒸馏…");
    try {
      const res = await api.knowledgeBackfill();
      const emb = res.embedding;
      if (emb) setProvider(`${emb.provider} / ${emb.model}`);
      await listRecent();
      const s = res.sessions;
      const sessionNote = s
        ? `；会话扫描 ${s.scanned}，写入 ${s.written}（偏好 ${s.preferences} · 决策 ${s.decisions} · 步骤 ${s.procedural} · 教训 ${s.reflections}）`
        : "";
      setMsg(`任务 ${res.indexed} 条${sessionNote}`);
    } catch {
      setMsg("补索引失败");
    }
  };

  const syncKnowledge = async () => {
    if (endpointMode !== "pc") {
      setMsg("侧栏切换到本地 PC 后，再同步本机和云端");
      console.info("[knowledge] sync skipped endpoint=%s", endpointMode);
      return;
    }
    setMsg("正在同步本机和云端知识库…");
    setSearching(true);
    setLoadError("");
    try {
      const res = await api.knowledgeSync();
      const text =
        res.status === "ok"
          ? "已与云端同步"
          : res.status === "offline"
            ? "云端暂时连不上，仍用本机副本"
            : res.status === "local"
              ? "还没绑定云端，仍用本机副本"
              : res.status === "authority"
                ? "当前就是云端正本"
                : "同步失败";
      console.info("[knowledge] sync status=%s cloud=%s", res.status, res.cloud || "-");
      await listRecent();
      setMsg(text);
    } catch (err) {
      console.error("[knowledge] sync failed", err);
      setMsg("同步失败");
      setLoadError(err instanceof Error ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  };

  const showInjectPreview = async () => {
    if (!q.trim()) {
      setMsg("请先输入关键词再预览注入");
      return;
    }
    try {
      const res = await api.knowledgeInjectPreview(q.trim(), {
        workspaceId: workspaceId || undefined,
        runtime: runtime === "all" ? undefined : runtime,
      });
      setPreview(res.block || "(无注入内容)");
      setMsg(`注入预览 ${res.hits.length} 条`);
    } catch {
      setMsg("注入预览失败");
    }
  };

  const openHit = (h: KnowledgeHit) => {
    console.info("[knowledge] open detail id=%s layer=%s facet=%s", h.id, h.layer, h.facet);
    setSelected(h);
  };

  const layerBadge = (layerName: string) => {
    const map: Record<string, string> = {
      L2: "bg-emerald-900/50 text-emerald-300",
      L3: "bg-sky-900/50 text-sky-300",
      L1: "bg-violet-900/50 text-violet-300",
      notes: "bg-slate-800 text-slate-400",
    };
    return map[layerName] || "bg-slate-800 text-slate-400";
  };

  return (
    <>
      <KnowledgeDetailDrawer
        hit={selected}
        onClose={() => setSelected(null)}
        onOpenTask={(id) => {
          setSelected(null);
          router.push(wp.taskDetail(id));
        }}
        onOpenSession={(id) => {
          setSelected(null);
          router.push(wp.sessionDetail(id));
        }}
        onOpenOutputs={(path) => {
          setSelected(null);
          router.push(`${wp.outputs()}?file=${encodeURIComponent(path)}`);
        }}
      />
      <PageHeader
        title="知识库"
        description={
          provider
            ? `${place || "个人知识库"} · L2×3 / L1×1 / L3×1 · 向量 ${provider}`
            : place || "L1 本体，L2 判断与做法，L3 实例。日志默认不召回"
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => void listRecent()}
              className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm hover:bg-slate-800"
            >
              刷新列表
            </button>
            <button
              onClick={showInjectPreview}
              className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm hover:bg-slate-800"
            >
              注入预览
            </button>
            <button
              onClick={backfill}
              className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm hover:bg-slate-800"
            >
              从任务与会话蒸馏
            </button>
            <button
              onClick={() => void syncKnowledge()}
              disabled={searching}
              className="rounded-lg border border-emerald-800 bg-emerald-950/40 px-3 py-1.5 text-sm text-emerald-200 hover:bg-emerald-900/40 disabled:opacity-50"
            >
              同步知识库
            </button>
          </div>
        }
      />

      <ContentPathEditor kind="knowledge" />

      <form
        onSubmit={search}
        className="mb-4 flex flex-wrap gap-2 rounded-xl border border-slate-800 bg-slate-900/50 p-4"
      >
        <select
          value={layer}
          onChange={(e) => setLayer(e.target.value)}
          className="rounded-lg border border-slate-700 bg-slate-800 px-2 py-2 text-sm"
        >
          {LAYER_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <select
          value={mode}
          onChange={(e) =>
            setMode(e.target.value as "hybrid" | "keyword" | "vector")
          }
          className="rounded-lg border border-slate-700 bg-slate-800 px-2 py-2 text-sm"
        >
          <option value="hybrid">混合</option>
          <option value="keyword">关键词</option>
          <option value="vector">向量</option>
        </select>
        <select
          value={runtime}
          onChange={(e) =>
            setRuntime(e.target.value as "all" | "openclaw" | "hermes")
          }
          className="rounded-lg border border-slate-700 bg-slate-800 px-2 py-2 text-sm"
        >
          <option value="all">全部运行时</option>
          <option value="openclaw">OpenClaw</option>
          <option value="hermes">Hermes</option>
        </select>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="留空显示最近卡片；输入后检索…"
          className="min-w-[240px] flex-1 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm"
        />
        <button
          type="submit"
          disabled={searching}
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm disabled:opacity-50"
        >
          {searching ? "加载中…" : q.trim() ? "检索" : "刷新"}
        </button>
      </form>

      {msg && <p className="mb-3 text-xs text-slate-500">{msg}</p>}
      {loadError && (
        <div className="mb-3 rounded-lg border border-rose-800 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          {loadError}
          <button
            type="button"
            onClick={() => void listRecent()}
            className="ml-3 underline"
          >
            重试
          </button>
        </div>
      )}

      {preview && (
        <pre className="mb-4 max-h-64 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 text-xs text-slate-300 whitespace-pre-wrap">
          {preview}
        </pre>
      )}

      {hits.length === 0 ? (
        <EmptyState
          title={
            searching
              ? "加载中…"
              : loadError
                ? "知识库加载失败"
                : "暂无知识卡片"
          }
          description={
            loadError ||
            "任务完成后会自动蒸馏；也可点「从任务与会话蒸馏」回填。有关键词时再检索。"
          }
          action={
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void listRecent()}
                className="rounded-lg border border-slate-600 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-800"
              >
                重试加载
              </button>
              <button
                type="button"
                onClick={() => void backfill()}
                className="rounded-lg border border-slate-600 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-800"
              >
                从任务与会话蒸馏
              </button>
            </div>
          }
        />
      ) : (
        <div className="space-y-2">
          {hits.map((h) => (
            <button
              key={h.id}
              type="button"
              onClick={() => openHit(h)}
              className="block w-full rounded-xl border border-slate-800 bg-slate-900/40 px-4 py-3 text-left hover:bg-slate-800/50"
            >
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span className={`rounded px-1.5 py-0.5 uppercase ${layerBadge(h.layer || "")}`}>
                  {h.layer || "?"}
                  {h.facet ? `/${h.facet}` : ""}
                </span>
                <span className="uppercase">{h.runtime || "—"}</span>
                <span>{h.agent_id || "—"}</span>
                {q.trim() ? <span>score {h.score}</span> : null}
                {(h.tags || []).slice(0, 4).map((t) => (
                  <span key={t} className="text-slate-600">
                    #{t}
                  </span>
                ))}
              </div>
              <p className="mt-1 text-sm text-slate-200">{h.title || h.source_id}</p>
              <p className="mt-1 line-clamp-2 text-xs text-slate-500">{h.snippet}</p>
            </button>
          ))}
        </div>
      )}
    </>
  );
}
