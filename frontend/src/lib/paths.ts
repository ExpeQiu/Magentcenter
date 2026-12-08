/** 集中路径构建，禁止硬编码路由字符串 */

const enc = (id: string) => encodeURIComponent(id);

export const DEFAULT_WORKSPACE_SLUG = "cyber";

export const paths = {
  root: (slug = DEFAULT_WORKSPACE_SLUG) => `/${slug}/tasks`,
  /** 控制台入口。语音对话没有任务页，落到会话，避免侧栏再把人送回首页。 */
  console: (slug = DEFAULT_WORKSPACE_SLUG, mode?: string) =>
    mode === "voice" ? `/${slug}/sessions` : `/${slug}/tasks`,
  workspace: (slug: string) => ({
    tasks: () => `/${slug}/tasks`,
    taskDetail: (id: string) => `/${slug}/tasks/detail?id=${enc(id)}`,
    projects: () => `/${slug}/projects`,
    projectDetail: (id: string) => `/${slug}/projects/detail?id=${enc(id)}`,
    agents: () => `/${slug}/agents`,
    ant: () => `/${slug}/ant`,
    iot: () => `/${slug}/iot`,
    agentDetail: (id: string) => `/${slug}/agents/${enc(id)}`,
    squads: () => `/${slug}/squads`,
    autopilots: () => `/${slug}/autopilots`,
    skills: () => `/${slug}/skills`,
    kanban: () => `/${slug}/kanban`,
    system: () => `/${slug}/system`,
    sessions: () => `/${slug}/sessions`,
    sessionDetail: (id: string) => `/${slug}/sessions/detail?id=${enc(id)}`,
    knowledge: () => `/${slug}/knowledge`,
    outputs: () => `/${slug}/outputs`,
    fleet: () => `/${slug}/fleet`,
    workItems: () => `/${slug}/work-items`,
    workItemDetail: (id: string) => `/${slug}/work-items/detail?id=${enc(id)}`,
    attention: () => `/${slug}/attention`,
  }),
} as const;

/** 旧版扁平路径 → 工作区路径 */
export const LEGACY_PREFIXES = [
  "tasks",
  "projects",
  "agents",
  "squads",
  "autopilots",
  "skills",
  "kanban",
  "system",
  "sessions",
  "knowledge",
  "outputs",
  "fleet",
] as const;
