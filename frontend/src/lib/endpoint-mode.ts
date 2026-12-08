import type { FleetNode } from "@/lib/types";

export type EndpointMode = "cloud" | "pc" | "hardware" | "voice";

export type NavKey =
  | "super"
  | "kanban"
  | "tasks"
  | "workItems"
  | "attention"
  | "workflow"
  | "agents"
  | "ant"
  | "iot"
  | "squads"
  | "autopilot"
  | "skills"
  | "fleet"
  | "system"
  | "sessions"
  | "knowledge"
  | "outputs";

export const MODE_ORDER: EndpointMode[] = ["cloud", "pc", "hardware", "voice"];

export const MODE_LABEL: Record<EndpointMode, string> = {
  cloud: "云服务器",
  pc: "本地PC-智能体平台",
  hardware: "智能硬件",
  voice: "语音对话",
};

export const CLOUD_TERMINAL_LABEL = "云端";

const NAV_BY_MODE: Record<EndpointMode, NavKey[]> = {
  cloud: ["super", "tasks", "workItems", "attention", "ant", "iot", "knowledge", "fleet", "system"],
  pc: [
    "super",
    "kanban",
    "tasks",
    "workItems",
    "attention",
    "workflow",
    "agents",
    "squads",
    "autopilot",
    "skills",
    "fleet",
    "system",
    "sessions",
    "iot",
    "knowledge",
    "outputs",
  ],
  hardware: ["super", "tasks", "workItems", "attention", "agents", "iot", "knowledge", "fleet", "system"],
  voice: ["super", "sessions", "iot", "knowledge"],
};

export function isEndpointMode(value: string): value is EndpointMode {
  return value === "cloud" || value === "pc" || value === "hardware" || value === "voice";
}

/** 云端服务（8080 或 deploy_profile=cloud）打开时，类别默认是「云服务器」，绑定终端是「云端」。 */
export function defaultEndpointMode(input: { port?: string; deployProfile?: string } = {}): EndpointMode {
  if ((input.port || "") === "8080") return "cloud";
  if ((input.deployProfile || "").trim().toLowerCase() === "cloud") return "cloud";
  return "pc";
}

export function navKeysForMode(mode: EndpointMode): NavKey[] {
  return NAV_BY_MODE[mode];
}

export function allowsCreateTask(mode: EndpointMode): boolean {
  return mode !== "voice";
}

function isComputerPlatform(platform: string): boolean {
  const value = platform.trim().toLowerCase();
  return value === "darwin" || value === "win32" || value === "windows";
}

export function modeOfNode(node: Pick<FleetNode, "mode" | "self" | "platform" | "bound">): EndpointMode {
  if (node.mode === "voice") return "voice";
  if (node.mode === "mcp") return "pc";
  if (node.self === true || node.mode === "local") return "pc";
  if (node.bound === true && isComputerPlatform(node.platform || "")) return "pc";
  return "hardware";
}

export function nodesForMode(nodes: FleetNode[], mode: EndpointMode): FleetNode[] {
  if (mode === "cloud") return [];
  return nodes
    .filter((node) => modeOfNode(node) === mode)
    .sort((a, b) => {
      if (a.online !== b.online) return a.online ? -1 : 1;
      return a.name.localeCompare(b.name, "zh");
    });
}

export function preferredDeviceId(nodes: FleetNode[], mode: EndpointMode, rememberedId: string): string {
  if (mode === "cloud") return "";
  const group = nodesForMode(nodes, mode);
  if (rememberedId && group.some((node) => node.id === rememberedId)) return rememberedId;
  if (mode === "pc") {
    const self = group.find((node) => node.self === true && node.online) || group.find((node) => node.self === true);
    if (self) return self.id;
  }
  const online = group.find((node) => node.online);
  return (online || group[0])?.id || "";
}

export function reconcileEndpoint(
  nodes: FleetNode[],
  mode: EndpointMode,
  deviceId: string
): { mode: EndpointMode; deviceId: string } {
  if (mode === "cloud") return { mode: "cloud", deviceId: "" };
  const group = nodesForMode(nodes, "pc");
  if (deviceId && group.some((node) => node.id === deviceId && node.self)) {
    return { mode: "pc", deviceId };
  }
  const self = group.find((node) => node.self);
  return { mode: "pc", deviceId: self?.id || "" };
}

/** 云端控制台只停留在云端。本机控制台可以回到自己的 PC，不能进入其他端的界面。 */
export function canAdoptMode(home: EndpointMode, mode: EndpointMode): boolean {
  if (mode === "cloud") return true;
  if (home === "cloud") return false;
  return mode === "pc";
}

export function canAdoptNode(home: EndpointMode, node: { self?: boolean }): boolean {
  if (home === "cloud") return false;
  return node.self === true;
}

export function restoreEndpoint(
  nodes: FleetNode[],
  rememberedMode: string,
  rememberedId: string,
  fallback: EndpointMode = "pc",
  picked = false
): { mode: EndpointMode; deviceId: string } {
  if (fallback === "cloud") return { mode: "cloud", deviceId: "" };
  const mode = isEndpointMode(rememberedMode) ? rememberedMode : "";
  if (picked && mode === "cloud") return { mode: "cloud", deviceId: "" };
  return reconcileEndpoint(nodes, "pc", rememberedId);
}

export function routeAllowed(pathname: string, hrefs: string[]): boolean {
  return hrefs.some((href) => {
    if (href === "/") return pathname === "/" || pathname === "";
    const base = href.replace(/\/$/, "");
    const path = pathname.replace(/\/$/, "") || "/";
    if (base === "/") return path === "/";
    return path === base || path.startsWith(`${base}/`);
  });
}

/** 当前模式进不了这个地址时，落到侧栏里第一个控制台页，而不是超级AI首页。 */
export function guardedRedirect(mode: EndpointMode, pathname: string, hrefs: string[]): string | null {
  if (mode === "pc") return null;
  if (routeAllowed(pathname, hrefs)) return null;
  const next = hrefs.find((href) => {
    const base = href.replace(/\/$/, "");
    return base !== "" && base !== "/";
  });
  if (!next) return null;
  const path = pathname.replace(/\/$/, "") || "/";
  const base = next.replace(/\/$/, "");
  if (path === base) return null;
  return next;
}

/** 上次在控制台选定的服务端。同一浏览器里后写入的已选模式优先。 */
export function storedEndpointMode(): EndpointMode | null {
  if (typeof sessionStorage === "undefined") return null;
  let picked: EndpointMode | null = null;
  let any: EndpointMode | null = null;
  for (let i = 0; i < sessionStorage.length; i += 1) {
    const key = sessionStorage.key(i) || "";
    if (!key.startsWith("agentcenter.endpointMode.")) continue;
    const mode = sessionStorage.getItem(key) || "";
    if (!isEndpointMode(mode)) continue;
    any = mode;
    const scope = key.slice("agentcenter.endpointMode.".length);
    if (sessionStorage.getItem(`agentcenter.endpointPicked.${scope}`) === "1") picked = mode;
  }
  return picked || any;
}
