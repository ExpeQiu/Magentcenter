"""Pydantic 请求/响应模型。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class AgentInfo(BaseModel):
    id: str
    name: str
    model: str = ""
    workspace: str = ""
    identity_name: str = ""
    identity_emoji: str = ""
    is_default: bool = False
    runtime: Literal["openclaw", "hermes"] = "openclaw"


class AgentStats(BaseModel):
    agent_id: str
    task_count: int = 0
    running_count: int = 0
    last_active_at: datetime | None = None
    runtime: str = ""


class RuntimeHealth(BaseModel):
    runtime: str
    available: bool = False
    version: str = ""


class HealthResponse(BaseModel):
    status: str
    openclaw_available: bool
    openclaw_version: str = ""
    hermes_available: bool = False
    hermes_version: str = ""
    runtimes: list[RuntimeHealth] = Field(default_factory=list)
    default_runtime: str = "openclaw"
    mock_mode: bool
    deploy_profile: str = "full"
    execution_slots: int = 0
    cloud_inbound_slots: int = 0
    protocol_version: int = 2
    center_id: str = ""


class WorkspaceInfo(BaseModel):
    id: str
    slug: str
    name: str
    description: str = ""
    created_at: datetime
    updated_at: datetime


class CreateWorkspaceRequest(BaseModel):
    slug: str
    name: str
    description: str = ""
    id: str | None = None


class GithubRepoRef(BaseModel):
    url: str
    ref: str = "main"
    default_branch_hint: str = ""


class LocalDirectoryRef(BaseModel):
    local_path: str
    label: str = ""


class ProjectResourceInfo(BaseModel):
    id: str
    project_id: str
    workspace_id: str
    resource_type: Literal["github_repo", "local_directory"]
    label: str = ""
    position: int = 0
    ref: GithubRepoRef | LocalDirectoryRef
    created_at: datetime
    updated_at: datetime


class CreateProjectResourceRequest(BaseModel):
    resource_type: Literal["github_repo", "local_directory"]
    label: str = ""
    ref: GithubRepoRef | LocalDirectoryRef


class UpdateProjectRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    color: str | None = None
    lead_type: Literal["agent", "member", ""] | None = None
    lead_id: str | None = None


class CreateTaskRequest(BaseModel):
    agent_id: str
    prompt: str
    system_prompt: str = ""
    runtime: Literal["openclaw", "hermes"] | None = None
    workspace_id: str = ""
    project_id: str = ""
    start_date: str = ""
    due_date: str = ""
    timeout: int | None = None
    resume_session_id: str | None = None
    # 空或 local = 协调器本机执行；auto = 在线设备；其它 = 指定设备
    node_id: str = ""
    # None = 跟随 Settings.knowledge_inject_enabled
    inject_knowledge: bool | None = None
    # 高风险且召回为空时仍派发，但记下「已跳过门禁」
    skip_knowledge_gate: bool = False
    # super_ai = 经超级AI；local = 任务台/Autopilot 等本地自闭环
    origin: Literal["local", "super_ai"] = "local"


class UpdateTaskRequest(BaseModel):
    start_date: str | None = None
    due_date: str | None = None
    project_id: str | None = None


class ProjectInfo(BaseModel):
    id: str
    workspace_id: str = ""
    name: str
    description: str = ""
    color: str = "slate"
    lead_type: str = ""
    lead_id: str = ""
    task_count: int = 0
    resource_count: int = 0
    created_at: datetime
    updated_at: datetime


class CreateProjectRequest(BaseModel):
    name: str
    description: str = ""
    color: str = "slate"
    workspace_id: str = ""
    lead_type: str = ""
    lead_id: str = ""
    id: str | None = None


class TaskInfo(BaseModel):
    id: str
    workspace_id: str = ""
    project_id: str = ""
    agent_id: str
    runtime: Literal["openclaw", "hermes"] = "openclaw"
    prompt: str
    system_prompt: str = ""
    status: str
    session_id: str = ""
    output: str = ""
    error: str = ""
    usage: TokenUsage | None = None
    duration_ms: int = 0
    start_date: str = ""
    due_date: str = ""
    node_id: str = ""
    owner_center_id: str = ""
    origin: str = "local"
    visibility: str = "private"
    lifecycle_status: str = ""
    execution_status: str = ""
    cancel_phase: str = ""
    attention_required: bool = False
    status_detail: str = ""
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    items: list[TaskInfo]
    total: int
    page: int
    page_size: int


class TaskEvent(BaseModel):
    id: int = 0
    type: str
    content: str = ""
    tool: str = ""
    call_id: str = ""
    input: dict[str, Any] | None = None
    output: str = ""
    status: str = ""
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class InstallSkillRequest(BaseModel):
    url: str = ""
    name: str = ""
    instructions: str = ""
    runtime: Literal["openclaw", "hermes"] = "openclaw"
    category: str = ""
    force: bool = False


class InstallSkillResult(BaseModel):
    """技能安装结果：OpenClaw 走 skill-agent 任务；Hermes 直调 CLI。"""

    runtime: Literal["openclaw", "hermes"]
    status: str  # queued | completed | failed
    identifier: str = ""
    message: str = ""
    task_id: str = ""
    task: TaskInfo | None = None


class AuditSkillRequest(BaseModel):
    skill_id: str


class CreateAutopilotRequest(BaseModel):
    name: str
    agent_id: str
    prompt: str
    cron: str = "3600"
    enabled: bool = True
    runtime: Literal["openclaw", "hermes"] = "openclaw"
    sync_to_openclaw: bool = False
    sync_to_hermes: bool = False


class SuperAiPending(BaseModel):
    """写操作确认单。前端原样带回，确认后才执行。"""

    action: Literal[
        "create_task",
        "call_peer",
        "ant_rule",
        "ant_policy",
        "fleet_bind",
        "fleet_unbind",
        "fleet_remove",
        "knowledge_write",
        "settings_roots",
        "settings_alert",
        "settings_provider",
    ]
    prompt: str
    agent_id: str = ""
    agent_name: str = ""
    runtime: Literal["openclaw", "hermes"] = "openclaw"
    node_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class SuperAiTurnRequest(BaseModel):
    request_id: str = Field(default="", max_length=128)
    text: str = ""
    workspace_slug: str = "cyber"
    pending: SuperAiPending | None = None
    last_href: str = ""
    confirmation_id: str = ""
    session_id: str = ""


class SuperAiTurnResponse(BaseModel):
    run_id: str
    reply: str
    intent: str
    service: str = ""
    href: str = ""
    pending: SuperAiPending | None = None
    task_id: str = ""
    task_status: str = ""
    confirmation_id: str = ""
    dispatch: bool = False


class SuperAiTurnCard(BaseModel):
    id: str
    at: int
    source: str
    session_id: str = ""
    request: str = ""
    reply: str = ""
    service: str = ""
    href: str = ""
    task_id: str = ""
    task_status: str = ""


class SuperAiProviderUpdate(BaseModel):
    base_url: str = ""
    model: str = ""
    api_key: str | None = None


class DeviceEnrollRequest(BaseModel):
    enroll_token: str
    device_id: str
    name: str = ""
    platform: Literal["esp32", "desktop"] = "esp32"


class DeviceEnrollResponse(BaseModel):
    device_id: str
    device_token: str
    name: str


class DevicePairStartRequest(BaseModel):
    device_id: str
    name: str = ""
    platform: Literal["esp32", "desktop"] = "esp32"


class DevicePairStartResponse(BaseModel):
    device_id: str
    code: str
    poll_secret: str
    bind_path: str
    expires_in: int


class DevicePairStatusRequest(BaseModel):
    device_id: str
    poll_secret: str


class DevicePairStatusResponse(BaseModel):
    status: Literal["pending", "ready", "expired"]
    device_id: str = ""
    name: str = ""
    device_token: str = ""
    expires_in: int = 0


class DevicePairClaimRequest(BaseModel):
    code: str


class DevicePairClaimResponse(BaseModel):
    device_id: str
    name: str
    status: str


class DeviceTurnRequest(BaseModel):
    request_id: str = Field(default="", max_length=128)
    text: str = ""
    workspace_slug: str = "cyber"
    pending: SuperAiPending | None = None
    channel: Literal["voice", "desktop"] = "voice"
    confirmation_id: str = ""
    session_id: str = ""


class DeviceTaskResponse(BaseModel):
    task_id: str
    status: str
    done: bool
    reply: str


class SopStepInfo(BaseModel):
    id: str
    sop_id: str
    position: int = 0
    title: str
    instruction: str = ""
    skill_name: str = ""


class SopInfo(BaseModel):
    id: str
    workspace_id: str = ""
    name: str
    description: str = ""
    step_count: int = 0
    run_count: int = 0
    steps: list[SopStepInfo] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CreateSopRequest(BaseModel):
    name: str
    description: str = ""
    workspace_id: str = ""


class UpdateSopRequest(BaseModel):
    name: str | None = None
    description: str | None = None


class CreateSopStepRequest(BaseModel):
    title: str
    instruction: str = ""
    skill_name: str = ""


class UpdateSopStepRequest(BaseModel):
    title: str | None = None
    instruction: str | None = None
    skill_name: str | None = None


class ReorderSopStepsRequest(BaseModel):
    step_ids: list[str]


class RunSopRequest(BaseModel):
    agent_id: str
    runtime: Literal["openclaw", "hermes"] | None = None


class SopRunResult(BaseModel):
    sop_id: str
    task_ids: list[str]


class ChainEvent(BaseModel):
    id: int
    kind: str
    run_id: str = ""
    task_id: str = ""
    actor_id: str = ""
    target_id: str = ""
    channel: str = ""
    intent: str = ""
    status: str = ""
    summary: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
