"use client";

import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { EmptyState } from "@/components/ui/empty-state";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/context/workspace-context";
import type { AntAgent, AntCatalog, AntDevice } from "@/lib/types";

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
        description="云端登记的全部智能体。在线、已绑定、且规则允许的才会被超级 AI 派发。"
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
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[720px] text-left text-sm">
                    <thead className="text-xs text-slate-500">
                      <tr>
                        <th className="px-4 py-2 font-medium">智能体</th>
                        <th className="px-4 py-2 font-medium">角色</th>
                        <th className="px-4 py-2 font-medium">状态</th>
                        <th className="px-4 py-2 font-medium">参与分派</th>
                        <th className="px-4 py-2 font-medium">何时调用</th>
                        <th className="px-4 py-2 font-medium">优先级</th>
                      </tr>
                    </thead>
                    <tbody>
                      {device.agents.map((agent) => (
                        <AgentRow
                          key={`${agent.runtime}:${agent.agent_id}`}
                          device={device}
                          agent={agent}
                          onSave={saveRule}
                        />
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          ))}
        </div>
      )}
    </>
  );
}

function AgentRow({
  device,
  agent,
  onSave,
}: {
  device: AntDevice;
  agent: AntAgent;
  onSave: (device: AntDevice, agent: AntAgent, patch: Partial<AntAgent>) => Promise<void>;
}) {
  const [whenText, setWhenText] = useState(agent.when_text);
  const [priority, setPriority] = useState(String(agent.priority));

  useEffect(() => {
    setWhenText(agent.when_text);
    setPriority(String(agent.priority));
  }, [agent.when_text, agent.priority]);

  return (
    <tr className="border-t border-slate-800/80">
      <td className="px-4 py-3">
        <p className="text-slate-100">{agent.name}</p>
        <p className="text-xs text-slate-500">
          {agent.runtime} · {agent.agent_id}
        </p>
      </td>
      <td className="px-4 py-3 text-slate-300">{agent.kind === "main" ? "main" : "子角色"}</td>
      <td className="px-4 py-3">
        <span className={agent.callable ? "text-emerald-300" : "text-slate-400"}>
          {statusLabel(device, agent)}
        </span>
      </td>
      <td className="px-4 py-3">
        <input
          type="checkbox"
          checked={agent.enabled}
          aria-label={`${agent.name} 参与分派`}
          onChange={(event) => onSave(device, agent, { enabled: event.target.checked })}
        />
      </td>
      <td className="px-4 py-3">
        <input
          value={whenText}
          onChange={(event) => setWhenText(event.target.value)}
          onBlur={() => {
            if (whenText !== agent.when_text) onSave(device, agent, { when_text: whenText });
          }}
          placeholder="写稿、改文案"
          className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm"
        />
      </td>
      <td className="px-4 py-3">
        <input
          value={priority}
          inputMode="numeric"
          onChange={(event) => setPriority(event.target.value)}
          onBlur={() => {
            const next = Math.min(9, Math.max(1, Number(priority) || 5));
            setPriority(String(next));
            if (next !== agent.priority) onSave(device, agent, { priority: next });
          }}
          className="w-16 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm"
        />
      </td>
    </tr>
  );
}
