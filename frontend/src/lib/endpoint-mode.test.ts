import assert from "node:assert/strict";
import test from "node:test";
import { MODE_LABEL, canAdoptMode, canAdoptNode, guardedRedirect, modeOfNode, navKeysForMode, nodesForMode, restoreEndpoint, storedEndpointMode } from "./endpoint-mode.ts";
import { paths } from "./paths.ts";

function hrefs(mode: "cloud" | "pc" | "hardware" | "voice", slug = "cyber"): string[] {
  const wp = paths.workspace(slug);
  const catalog = {
    super: "/",
    kanban: wp.kanban(),
    tasks: wp.tasks(),
    workItems: wp.workItems(),
    attention: wp.attention(),
    workflow: wp.projects(),
    agents: wp.agents(),
    ant: wp.ant(),
    iot: wp.iot(),
    squads: wp.squads(),
    autopilot: wp.autopilots(),
    skills: wp.skills(),
    fleet: wp.fleet(),
    system: wp.system(),
    sessions: wp.sessions(),
    knowledge: wp.knowledge(),
    outputs: wp.outputs(),
  };
  return navKeysForMode(mode).map((key) => catalog[key]);
}

test("voice mode re-entering tasks stays in console", () => {
  const next = guardedRedirect("voice", "/cyber/tasks", hrefs("voice"));
  assert.equal(next, "/cyber/sessions");
  assert.notEqual(next, "/");
});

test("cloud console includes the shared knowledge base", () => {
  assert.ok(hrefs("cloud").includes("/cyber/ant"));
  assert.ok(!hrefs("pc").includes("/cyber/ant"));
  assert.ok(hrefs("cloud").includes("/cyber/knowledge"));
  assert.ok(hrefs("hardware").includes("/cyber/knowledge"));
  assert.ok(hrefs("voice").includes("/cyber/knowledge"));
  for (const mode of ["cloud", "pc", "hardware", "voice"] as const) {
    const links = hrefs(mode);
    const knowledge = links.indexOf("/cyber/knowledge");
    assert.equal(links[knowledge - 1], "/cyber/iot");
  }
});

test("cloud and hardware can open tasks", () => {
  assert.equal(guardedRedirect("cloud", "/cyber/tasks", hrefs("cloud")), null);
  assert.equal(guardedRedirect("hardware", "/cyber/tasks/", hrefs("hardware")), null);
});

test("local pc is not forced off an extra page", () => {
  assert.equal(guardedRedirect("pc", "/cyber/projects", hrefs("pc")), null);
});

test("cloud leaves a pc-only page for tasks, not the homepage", () => {
  assert.equal(guardedRedirect("cloud", "/cyber/kanban", hrefs("cloud")), "/cyber/tasks");
});

test("console entry follows the stored server mode", () => {
  const store = new Map<string, string>();
  const sessionStorage = {
    get length() {
      return store.size;
    },
    key(index: number) {
      return [...store.keys()][index] ?? null;
    },
    getItem(key: string) {
      return store.get(key) ?? null;
    },
  };
  Object.defineProperty(globalThis, "sessionStorage", { value: sessionStorage, configurable: true });
  store.set("agentcenter.endpointMode.cyber", "cloud");
  store.set("agentcenter.endpointMode.ws-1", "voice");
  store.set("agentcenter.endpointPicked.ws-1", "1");
  assert.equal(storedEndpointMode(), "voice");
  assert.equal(paths.console("cyber", storedEndpointMode() || undefined), "/cyber/sessions");
});

test("mcp platform sits with the local pc agent platforms", () => {
  assert.equal(MODE_LABEL.pc, "本地PC-智能体平台");
  const mcp = { id: "mcp-1", name: "jiabao", mode: "mcp", platform: "mcp", bound: true, self: false, online: true };
  const plugin = { id: "pi", name: "pi", mode: "plugin", platform: "linux", bound: true, self: false, online: true };
  assert.equal(modeOfNode(mcp), "pc");
  assert.equal(modeOfNode(plugin), "hardware");
  assert.deepEqual(nodesForMode([mcp, plugin], "pc").map((node) => node.id), ["mcp-1"]);
});

test("cloud console stays on cloud and does not enter another endpoint", () => {
  assert.equal(canAdoptMode("cloud", "cloud"), true);
  assert.equal(canAdoptMode("cloud", "pc"), false);
  assert.equal(canAdoptMode("cloud", "hardware"), false);
  assert.equal(canAdoptMode("cloud", "voice"), false);
  assert.equal(canAdoptNode("cloud", { self: true }), false);
  assert.equal(canAdoptNode("pc", { self: true }), true);
  assert.equal(canAdoptNode("pc", { self: false }), false);
  assert.deepEqual(restoreEndpoint([], "voice", "peer-1", "cloud", true), {
    mode: "cloud",
    deviceId: "",
  });
});
