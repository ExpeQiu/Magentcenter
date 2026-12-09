"use client";

import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { EmptyState } from "@/components/ui/empty-state";
import { MarkdownPreview } from "@/components/outputs/markdown-preview";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/context/workspace-context";
import type { AntAgent, AntCatalog, AntCharter, AntDevice } from "@/lib/types";

const STRATEGY_LABEL: Record<string, string> = {
  role_first: "先对子角色，对不上再 main",
  main_only: "只派给 main",
};

function statusLabel(device: AntDevice, agent: AntAgent): string {
  if (!device.bound) return "未绑定";
  if (!device.online) return "离线";
  if (agent.presence !== "bound") return "仅发现";
  if (!agent.enabled) return "已停用";
  if (device.strategy === "main_only" && agent.kind !== "main") return "策略跳过";
  return agent.callable ? "可派发" : "不可派发";
}

export function AntPage() {
  const { workspaceId } = useWorkspace();
  const [catalog, setCatalog] = useState<AntCatalog | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [opened, setOpened] = useState<{ device: AntDevice; agent: AntAgent } | null>(null);

  const load = useCallback(() => {
    setError("");
    api
      .antCatalog(workspaceId)
      .then((data) => {
        setCatalog(data);
        console.info(
          "ant catalog",
          JSON.stringify({ devices: data.devices.length, agents: data.agent_count })
        );
      })
      .catch((err) => {
        console.error(err);
        setCatalog(null);
        setError(err instanceof Error ? err.message : "读不到登记册");
      })
      .finally(() => setLoading(false));
  }, [workspaceId]);

  useEffect(() => {
    load();
  }, [load]);

  const savePolicy = async (device: AntDevice, strategy: string) => {
    setNotice("");
    try {
      await api.antSavePolicy({ node_id: device.node_id, strategy });
      console.info("ant policy", device.node_id, strategy);
      setNotice(`${device.name} 的分派已改为${STRATEGY_LABEL[strategy] || strategy}`);
      load();
    } catch (err) {
      console.error(err);
      setError(err instanceof Error ? err.message : "策略没保存");
    }
  };

  const saveRule = async (device: AntDevice, agent: AntAgent, patch: Partial<AntAgent>) => {
    const next = { ...agent, ...patch };
    setNotice("");
    try {
      await api.antSaveRule({
        node_id: device.node_id,
        runtime: next.runtime,
        agent_id: next.agent_id,
        enabled: next.enabled,
        when_text: next.when_text,
        priority: next.priority,
      });
      console.info("ant rule", device.node_id, next.runtime, next.agent_id, next.enabled);
      setNotice(`已保存 ${next.name}`);
      load();
    } catch (err) {
      console.error(err);
      setError(err instanceof Error ? err.message : "规则没保存");
    }
  };

  if (loading) {
    return <p className="text-slate-500">加载中…</p>;
  }

  return (
    <>
      <PageHeader
        title="Ant"
        description="智能体平台上的智能体。离线设备不留在这张登记册；子智能体不再上报就会注销。在线、已绑定、且规则允许的才会被超级 AI 派发。智能硬件和语音设备在 IOT。"
      />
      {error && <p className="mb-3 text-sm text-rose-300">{error}</p>}
      {notice && <p className="mb-3 text-sm text-emerald-300">{notice}</p>}
      {!catalog || catalog.devices.length === 0 ? (
        <EmptyState title="还没有登记的设备" description="设备握手并上报智能体之后，会出现在这里。" />
      ) : (
        <div className="space-y-6">
          {catalog.devices.map((device) => (
            <section key={device.node_id} className="rounded-xl border border-slate-800 bg-slate-950/40">
              <div className="flex flex-col gap-3 border-b border-slate-800 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h2 className="text-sm font-semibold text-slate-100">{device.name}</h2>
                  <p className="mt-1 text-xs text-slate-500">
                    {device.online ? "在线" : "离线"}
                    {device.bound ? " · 已绑定" : " · 未绑定"}
                    {` · 执行中 ${device.running_count} · 排队 ${device.queued_count}`}
                  </p>
                </div>
                <label className="flex items-center gap-2 text-xs text-slate-400">
                  分派
                  <select
                    value={device.strategy}
                    onChange={(event) => savePolicy(device, event.target.value)}
                    className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-slate-200"
                  >
                    <option value="role_first">{STRATEGY_LABEL.role_first}</option>
                    <option value="main_only">{STRATEGY_LABEL.main_only}</option>
                  </select>
                </label>
              </div>
              {device.agents.length === 0 ? (
                <p className="px-4 py-6 text-sm text-slate-500">这台设备还没有上报智能体。</p>
              ) : (
                <div className="grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3">
                  {device.agents.map((agent) => (
                    <AgentCard
                      key={`${agent.runtime}:${agent.agent_id}`}
                      device={device}
                      agent={agent}
                      selected={
                        opened?.device.node_id === device.node_id &&
                        opened.agent.runtime === agent.runtime &&
                        opened.agent.agent_id === agent.agent_id
                      }
                      onOpen={() => setOpened({ device, agent })}
                      onSave={saveRule}
                    />
                  ))}
                </div>
              )}
            </section>
          ))}
        </div>
      )}
      {opened && (
        <CharterPanel
          device={opened.device}
          agent={opened.agent}
          onClose={() => setOpened(null)}
        />
      )}
    </>
  );
}

function AgentCard({
  device,
  agent,
  selected,
  onOpen,
  onSave,
}: {
  device: AntDevice;
  agent: AntAgent;
  selected: boolean;
  onOpen: () => void;
  onSave: (device: AntDevice, agent: AntAgent, patch: Partial<AntAgent>) => Promise<void>;
}) {
  const [whenText, setWhenText] = useState(agent.when_text);
  const [priority, setPriority] = useState(String(agent.priority));

  useEffect(() => {
    setWhenText(agent.when_text);
    setPriority(String(agent.priority));
  }, [agent.when_text, agent.priority]);

  return (
    <article
      className={`rounded-xl border bg-slate-900/50 p-4 ${
        selected ? "border-indigo-400" : "border-slate-800"
      }`}
    >
      <button type="button" onClick={onOpen} className="w-full text-left">
        <p className="truncate text-sm font-medium text-slate-100">{agent.name}</p>
        <p className="mt-1 truncate text-xs text-slate-500">
          {agent.runtime} · {agent.agent_id}
        </p>
        {agent.duty ? (
          <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-slate-400">{agent.duty}</p>
        ) : null}
        <p className="mt-2 flex items-center justify-between gap-2 text-xs">
          <span className="text-slate-400">{agent.kind === "main" ? "main" : "子角色"}</span>
          <span className={agent.callable ? "text-emerald-300" : "text-slate-400"}>
            {statusLabel(device, agent)}
          </span>
        </p>
      </button>
      <div className="mt-3 space-y-2 border-t border-slate-800 pt-3">
        <label className="flex items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={agent.enabled}
            aria-label={`${agent.name} 参与分派`}
            onChange={(event) => onSave(device, agent, { enabled: event.target.checked })}
          />
          参与分派
        </label>
        <input
          value={whenText}
          onChange={(event) => setWhenText(event.target.value)}
          onBlur={() => {
            if (whenText !== agent.when_text) onSave(device, agent, { when_text: whenText });
          }}
          placeholder="负责：结构评审。不负责：写稿。"
          aria-label={`${agent.name} 何时调用`}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm"
        />
        <label className="flex items-center gap-2 text-xs text-slate-400">
          优先级
          <input
            value={priority}
            inputMode="numeric"
            aria-label={`${agent.name} 优先级`}
            onChange={(event) => setPriority(event.target.value)}
            onBlur={() => {
              const next = Math.min(9, Math.max(1, Number(priority) || 5));
              setPriority(String(next));
              if (next !== agent.priority) onSave(device, agent, { priority: next });
            }}
            className="w-16 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm text-slate-200"
          />
        </label>
      </div>
    </article>
  );
}

function CharterPanel({
  device,
  agent,
  onClose,
}: {
  device: AntDevice;
  agent: AntAgent;
  onClose: () => void;
}) {
  const [charter, setCharter] = useState<AntCharter | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let stop = false;
    setLoading(true);
    setError("");
    setCharter(null);
    api
      .antCharter(agent.runtime, agent.agent_id)
      .then((data) => {
        if (!stop) setCharter(data);
      })
      .catch((err) => {
        console.error(err);
        if (!stop) setError(err instanceof Error ? err.message : "读不到 Agent.md");
      })
      .finally(() => {
        if (!stop) setLoading(false);
      });
    return () => {
      stop = true;
    };
  }, [agent.runtime, agent.agent_id]);

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-950/70" onClick={onClose}>
      <aside
        className="flex h-full w-full max-w-2xl flex-col border-l border-slate-800 bg-slate-950 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 px-5 py-4">
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-slate-100">{agent.name}</p>
            <p className="mt-1 truncate text-xs text-slate-500">
              {device.name} · {agent.runtime} · {agent.agent_id}
              {charter?.filename ? ` · ${charter.filename}` : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-2 py-1 text-xs text-slate-300"
          >
            关闭
          </button>
        </div>
        {loading ? (
          <p className="px-5 py-6 text-sm text-slate-500">正在读取 Agent.md…</p>
        ) : error ? (
          <p className="px-5 py-6 text-sm text-rose-300">{error}</p>
        ) : charter?.found ? (
          <MarkdownPreview content={charter.content} />
        ) : (
          <p className="px-5 py-6 text-sm text-slate-500">这个智能体还没有 Agent.md。</p>
        )}
      </aside>
    </div>
  );
}
