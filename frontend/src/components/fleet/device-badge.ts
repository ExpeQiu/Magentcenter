export type DeviceBadge = "cloud" | "local" | "platform" | "voice" | "edge";

export const DEVICE_BADGE_LABEL: Record<DeviceBadge, string> = {
  cloud: "云端",
  local: "本机",
  platform: "智能体平台",
  voice: "语音",
  edge: "边缘",
};

export const DEVICE_BADGE_CLASS: Record<DeviceBadge, string> = {
  cloud: "text-sky-300",
  local: "text-emerald-300",
  platform: "text-indigo-300",
  voice: "text-amber-200",
  edge: "text-cyan-300",
};

/** 接入方式决定标签，不看设备名字。 */
export function deviceBadge(mode: string | undefined, local: boolean, kind: "cloud" | "device" | "agent" = "device"): DeviceBadge {
  if (kind === "cloud") return "cloud";
  if (mode === "voice") return "voice";
  if (mode === "mcp") return "platform";
  if (local || mode === "local") return "local";
  return "edge";
}
