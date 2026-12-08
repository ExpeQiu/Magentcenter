"use client";

import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { EmptyState } from "@/components/ui/empty-state";
import { DEVICE_BADGE_CLASS } from "@/components/fleet/device-badge";
import { DeviceBadgeIcon } from "@/components/fleet/device-badge-icon";
import { useTerminal } from "@/lib/context/terminal-context";
import { modeOfNode } from "@/lib/endpoint-mode";
import type { FleetNode } from "@/lib/types";

function directionLabel(direction: string): string {
  if (direction === "collect") return "采集";
  if (direction === "control") return "控制";
  return direction;
}

function DeviceRow({ node }: { node: FleetNode }) {
  const voice = modeOfNode(node) === "voice";
  const badge = voice ? "voice" : "edge";
  const signals = voice ? [] : node.signals || [];
  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-800 bg-slate-950 ${DEVICE_BADGE_CLASS[badge]}`}>
        <DeviceBadgeIcon badge={badge} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm text-slate-100">{node.name || node.id}</p>
        {signals.map((signal) => (
          <p key={signal.id} className="truncate text-[11px] text-slate-500">
            {signal.name} · {directionLabel(signal.direction)} · {signal.state === "connected" ? "已连接" : signal.state}
          </p>
        ))}
      </div>
      <span className={`shrink-0 text-xs ${node.online ? "text-emerald-300" : "text-slate-500"}`}>
        {node.online ? "在线" : "离线"}
      </span>
    </li>
  );
}

function Drawer({
  title,
  hint,
  nodes,
}: {
  title: string;
  hint: string;
  nodes: FleetNode[];
}) {
  const [open, setOpen] = useState(true);
  const online = nodes.filter((node) => node.online).length;
  return (
    <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950/40">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-slate-900/60"
      >
        <span className={`text-slate-500 transition ${open ? "rotate-90" : ""}`} aria-hidden>
          ›
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-semibold text-slate-100">{title}</span>
          <span className="mt-0.5 block text-xs text-slate-500">{hint}</span>
        </span>
        <span className="shrink-0 text-xs text-slate-400">
          {online} 在线 / {nodes.length}
        </span>
      </button>
      {open && (
        nodes.length === 0 ? (
          <p className="border-t border-slate-800 px-4 py-6 text-sm text-slate-500">还没有设备。</p>
        ) : (
          <ul className="divide-y divide-slate-800 border-t border-slate-800">
            {nodes.map((node) => (
              <DeviceRow key={node.id} node={node} />
            ))}
          </ul>
        )
      )}
    </section>
  );
}

export function IotPage() {
  const { nodes } = useTerminal();
  const hardware = nodes
    .filter((node) => modeOfNode(node) === "hardware")
    .sort((a, b) => a.name.localeCompare(b.name, "zh"));
  const voice = nodes
    .filter((node) => modeOfNode(node) === "voice")
    .sort((a, b) => a.name.localeCompare(b.name, "zh"));

  return (
    <>
      <PageHeader
        title="IOT"
        description="联网的 IOT 设备。展开抽屉查看智能硬件和语音对话设备是否在线。"
      />
      {hardware.length === 0 && voice.length === 0 ? (
        <EmptyState title="还没有 IOT 设备" description="智能硬件或语音设备接入之后，会出现在这里。" />
      ) : (
        <div className="space-y-3">
          <Drawer title="智能硬件" hint="通过连接器接入的硬件。已连接的蓝牙音频口是一条控制信号。" nodes={hardware} />
          <Drawer title="语音对话" hint="语音终端。只对话，不进入 Ant 派发。" nodes={voice} />
        </div>
      )}
    </>
  );
}
