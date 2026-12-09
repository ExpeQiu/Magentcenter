export interface AgentStats {
  agent_id: string;
  task_count: number;
  running_count: number;
  last_active_at: string | null;
}

export type RuntimeName = "openclaw" | "hermes";

export interface AgentInfo {
  id: string;
  name: string;
  model: string;
  workspace: string;
  identity_name: string;
  identity_emoji: string;
  is_default: boolean;
  runtime: RuntimeName;
  node_id?: string;
  node_name?: string;
}

export interface WorkspaceInfo {
  id: string;
  slug: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface ChainEvent {
  id: number;
  kind: string;
  run_id: string;
  task_id: string;
  actor_id: string;
  target_id: string;
  channel: string;
  intent: string;
  status: string;
  summary: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface WorkItemInfo {
  id: string;
  title: string;
  goal: string;
  status: string;
  wait_reason: string;
  task_id: string;
  conversation_id: string;
  workspace_id: string;
  owner_center_id: string;
  requirement_revision: number;
  state_version: number;
  accepted_artifact_id: string;
  created_at: string;
  updated_at: string;
}

export interface AttentionItem {
  id: string;
  kind: string;
  summary: string;
  task_id: string;
  execution_id: string;
  work_item_id: string;
  status?: string;
  created_at?: string;
}

export interface TaskInfo {
  id: string;
  workspace_id: string;
  project_id: string;
  agent_id: string;
  runtime: RuntimeName;
  prompt: string;
  system_prompt: string;
  status: string;
  session_id: string;
  output: string;
  error: string;
  duration_ms: number;
  start_date: string;
  due_date: string;
  node_id?: string;
  owner_center_id?: string;
  origin?: string;
  visibility?: string;
  lifecycle_status?: string;
  execution_status?: string;
  cancel_phase?: string;
  attention_required?: boolean;
  status_detail?: string;
  created_at: string;
  updated_at: string;
}

export interface FleetAgent {
  id: string;
  name: string;
  runtime: RuntimeName;
  model: string;
}

export interface FleetScan {
  node_id: string;
  hostname: string;
  platform: string;
  name: string;
  agents: FleetAgent[];
}

export interface HardwareSignal {
  id: string;
  name: string;
  kind: string;
  direction: "collect" | "control" | string;
  state: string;
}

export interface FleetNode {
  id: string;
  name: string;
  runtimes: string[];
  agents: FleetAgent[];
  seen: FleetAgent[];
  hostname: string;
  platform: string;
  mode: "plugin" | "webhook" | "local" | "voice" | "mcp";
  webhook_url: string;
  online: boolean;
  enrolled: boolean;
  bound: boolean;
  workspace_id: string;
  last_seen: string | null;
  load: number | null;
  running_count: number;
  queued_count: number;
  capabilities?: string[];
  signals?: HardwareSignal[];
  handshake?: "" | "pending" | "ok" | "failed" | string;
  handshake_at?: string | null;
  self?: boolean;
  addresses?: string[];
}

export interface AntAgent {
  runtime: "openclaw" | "hermes" | string;
  agent_id: string;
  name: string;
  model: string;
  duty?: string;
  presence: "bound" | "seen" | string;
  kind: "main" | "sub" | string;
  enabled: boolean;
  when_text: string;
  priority: number;
  callable: boolean;
}

export interface AntDevice {
  node_id: string;
  name: string;
  online: boolean;
  bound: boolean;
  mode: string;
  strategy: "role_first" | "main_only" | string;
  running_count: number;
  queued_count: number;
  agents: AntAgent[];
}

export interface AntCatalog {
  devices: AntDevice[];
  agent_count: number;
}

export interface AntCharter {
  runtime: string;
  agent_id: string;
  filename: string;
  content: string;
  found: boolean;
}

export interface FleetPeer {
  id: string;
  name: string;
  hostname: string;
  platform: string;
  mode: string;
  online: boolean;
  runtimes: string[];
  agents: FleetAgent[];
  capabilities: string[];
}

export interface FleetLink {
  cloud_url: string;
  state: "" | "ok" | "failed" | string;
  detail: string;
  at: string;
  node_id: string;
  bound: boolean;
  local_cloud: boolean;
  agents: FleetAgent[];
  capabilities: string[];
  peers: FleetPeer[];
  enroll_configured: boolean;
}

export interface TaskListResponse {
  items: TaskInfo[];
  total: number;
  page: number;
  page_size: number;
}

export interface SquadInfo {
  id: string;
  name: string;
  leader: string;
  members: string[];
  description: string;
  runtime?: RuntimeName;
}

export interface SkillInfo {
  id: string;
  name: string;
  path: string;
  description: string;
  description_full?: string;
  version?: string;
  owner?: string;
  disable_model_invocation?: boolean;
  allowed_tools?: string[];
  emoji?: string;
  archived?: boolean;
  runtime?: RuntimeName | string;
  status?: string;
  category?: string;
  bound?: boolean;
}

export interface SkillCapture {
  capture_id: string;
  task_id?: string;
  runtime?: string;
  task_summary?: string;
  explicit?: boolean;
  refined?: boolean;
  path?: string;
  timestamp?: string;
}

export interface SkillMineRecord {
  id?: string;
  name: string;
  runtime: string;
  description?: string;
  status: string;
  skill_class?: string;
  capture_id?: string;
  fail_count?: number;
  archived?: boolean;
  confidence?: number;
}

export interface KanbanBoard {
  slug: string;
  name: string;
  current: boolean;
  counts: string;
}

export interface KanbanTask {
  id: string;
  title: string;
  body: string;
  assignee: string;
  status: string;
  priority: number;
  workspace_kind?: string;
  created_at?: number | null;
  skills?: string[];
  runtime?: string;
}

export interface SwarmNode {
  id: string;
  role: "root" | "worker" | "verifier" | "synthesizer" | string;
  title: string;
  assignee: string;
  status: string;
}

export interface SwarmEdge {
  from_id: string;
  to_id: string;
}

export interface SwarmGraph {
  root_id: string;
  goal: string;
  worker_ids: string[];
  verifier_id: string;
  synthesizer_id: string;
  nodes: SwarmNode[];
  edges: SwarmEdge[];
}

export interface InstallSkillResult {
  runtime: RuntimeName;
  status: string;
  identifier: string;
  message: string;
  task_id: string;
  task: TaskInfo | null;
}

export interface AlertSettings {
  webhook_url_set: boolean;
  webhook_url_masked: string;
  cron_alert_interval: number;
  cron_alert_enabled: boolean;
  gateway_alert_enabled: boolean;
  disk_alert_threshold: number;
  persisted?: boolean;
  profile?: string;
  profiles?: string[];
}

export interface EmbeddingStatus {
  provider: string;
  model: string;
  api_url_set?: boolean;
  dim?: number | null;
  mock?: boolean;
}

export type KnowledgeKind =
  | "playbook"
  | "precedent"
  | "incident"
  | "artifact_ref"
  | "shared_fact"
  | "archive"
  | string;

export interface KnowledgeHit {
  id: string;
  kind: KnowledgeKind;
  layer?: string;
  facet?: string;
  source_type: string;
  source_id: string;
  runtime: string;
  agent_id: string;
  session_id: string;
  workspace_id?: string;
  title: string;
  snippet: string;
  status: string;
  tags?: string[];
  payload?: Record<string, unknown>;
  score: number;
  created_at: string;
}

export interface KnowledgeInjectPreview {
  block: string;
  hits: KnowledgeHit[];
}

export interface OutputEntry {
  name: string;
  path: string;
  kind: "dir" | "file" | string;
  source: "openclaw" | "hermes" | string;
  mtime: string;
  size: number;
  ext?: string;
}

export interface OutputFile {
  path: string;
  name: string;
  source: string;
  mtime: string;
  size: number;
  content: string;
  ext?: string;
  previewable?: boolean;
}

export interface OutputExtraRoot {
  name: string;
  readable: boolean;
  message?: string;
}

export interface OutputStatus {
  status: string;
  readable: boolean;
  root_name: string;
  message: string;
  extra_roots?: OutputExtraRoot[];
}

export interface SkillDetail extends SkillInfo {
  body_preview: string;
  skill_md_path: string;
}

export interface GithubRepoRef {
  url: string;
  ref: string;
  default_branch_hint?: string;
}

export interface LocalDirectoryRef {
  local_path: string;
  label?: string;
}

export interface ProjectResourceInfo {
  id: string;
  project_id: string;
  workspace_id: string;
  resource_type: "github_repo" | "local_directory";
  label: string;
  position: number;
  ref: GithubRepoRef | LocalDirectoryRef;
  created_at: string;
  updated_at: string;
}

export interface ProjectInfo {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  color: string;
  lead_type: string;
  lead_id: string;
  task_count: number;
  resource_count: number;
  created_at: string;
  updated_at: string;
}

export interface SopStepInfo {
  id: string;
  sop_id: string;
  position: number;
  title: string;
  instruction: string;
  skill_name: string;
}

export interface SopInfo {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  step_count: number;
  run_count: number;
  steps: SopStepInfo[];
  created_at: string;
  updated_at: string;
}

export interface SopRunResult {
  sop_id: string;
  task_ids: string[];
}

export interface AutopilotInfo {
  id: string;
  name: string;
  agent_id: string;
  prompt: string;
  cron: string;
  enabled: boolean;
  last_run: string | null;
  created_at: string;
  source?: string;
  openclaw_id?: string;
  hermes_id?: string;
  runtime?: RuntimeName | string;
  status?: string;
  schedule?: string;
}

export interface GatewayStatus {
  running: boolean;
  pid: number;
  port: number;
  version: string;
  dashboard_url: string;
  probe_ok: boolean;
}

export interface CronJobInfo {
  id: string;
  name: string;
  agent_id: string;
  schedule: string;
  status: string;
  enabled: boolean;
  next_run: string;
  last_run: string;
  last_status: string;
  source: string;
  runtime?: RuntimeName | string;
}

export interface SessionMessage {
  role: string;
  content: string;
  timestamp: string;
}

export interface SessionDetail {
  session_id: string;
  agent_id: string;
  key: string;
  model: string;
  updated_at: string;
  total_tokens: number;
  messages: SessionMessage[];
  runtime?: RuntimeName | string;
}

export interface SessionInfo {
  session_id: string;
  agent_id: string;
  key: string;
  model: string;
  updated_at: string;
  age_ms: number;
  total_tokens: number;
  kind: string;
  runtime?: RuntimeName | string;
}

export interface RuntimePane {
  runtime: RuntimeName | string;
  available: boolean;
  version: string;
  gateway: GatewayStatus;
}

export interface RecentAlert {
  at: string;
  count: number;
  sent: boolean;
  jobs: string[];
  kind?: "cron" | "gateway" | string;
}

export interface SystemStatus {
  gateway: GatewayStatus;
  runtimes?: RuntimePane[];
  cron_jobs: CronJobInfo[];
  cron_errors: CronJobInfo[];
  sessions_count: number;
  sessions: SessionInfo[];
  checked_at: string;
}

export interface HealthResponse {
  status: string;
  openclaw_available: boolean;
  openclaw_version: string;
  hermes_available?: boolean;
  hermes_version?: string;
  default_runtime?: RuntimeName | string;
  mock_mode: boolean;
  deploy_profile?: string;
}

export interface StreamEvent {
  type: string;
  content?: string;
  tool?: string;
  output?: string;
  status?: string;
  timestamp?: string;
  id?: number;
}

export type TaskViewMode = "list" | "board" | "gantt";
export type TaskStatusFilter = "all" | "queued" | "running" | "completed" | "failed";
