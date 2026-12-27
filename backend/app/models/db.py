"""SQLAlchemy 数据库模型。"""

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class WorkspaceRecord(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ProjectRecord(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(32), default="slate")
    lead_type: Mapped[str] = mapped_column(String(32), default="")
    lead_id: Mapped[str] = mapped_column(String(128), default="")
    task_count: Mapped[int] = mapped_column(Integer, default=0)
    resource_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class SopRecord(Base):
    __tablename__ = "sops"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    step_count: Mapped[int] = mapped_column(Integer, default=0)
    run_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class SopStepRecord(Base):
    __tablename__ = "sop_steps"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    sop_id: Mapped[str] = mapped_column(String(36), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(256))
    instruction: Mapped[str] = mapped_column(Text, default="")
    skill_name: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ProjectResourceRecord(Base):
    __tablename__ = "project_resources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(String(64), index=True)
    resource_type: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(128), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    ref_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class TaskRecord(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    project_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    agent_id: Mapped[str] = mapped_column(String(128), index=True)
    runtime: Mapped[str] = mapped_column(String(32), index=True, default="openclaw")
    prompt: Mapped[str] = mapped_column(Text)
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), index=True, default="queued")
    session_id: Mapped[str] = mapped_column(String(128), default="")
    output: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    usage_json: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    start_date: Mapped[str] = mapped_column(String(16), default="")
    due_date: Mapped[str] = mapped_column(String(16), default="")
    node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    owner_center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    origin: Mapped[str] = mapped_column(String(32), default="local")
    visibility: Mapped[str] = mapped_column(String(32), default="private")
    lifecycle_status: Mapped[str] = mapped_column(String(32), default="")
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ChainRecord(Base):
    """跨设备信息链。一条任务从开口到回写的经过都在这里。"""

    __tablename__ = "chain_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32), index=True, default="")
    run_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    actor_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    target_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    channel: Mapped[str] = mapped_column(String(16), default="")
    intent: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(32), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TaskEventRecord(Base):
    __tablename__ = "task_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(Text, default="")
    tool: Mapped[str] = mapped_column(String(128), default="")
    call_id: Mapped[str] = mapped_column(String(128), default="")
    event_json: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AutopilotRecord(Base):
    __tablename__ = "autopilots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    agent_id: Mapped[str] = mapped_column(String(128), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    cron: Mapped[str] = mapped_column(String(64), default="3600")
    enabled: Mapped[bool] = mapped_column(Integer, default=1)
    openclaw_id: Mapped[str] = mapped_column(String(64), default="")
    hermes_id: Mapped[str] = mapped_column(String(64), default="")
    runtime: Mapped[str] = mapped_column(String(32), default="openclaw")
    last_run: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AlertRecord(Base):
    """持久化告警历史（Cron / Gateway / Disk）。"""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[str] = mapped_column(String(64), index=True, default="")
    kind: Mapped[str] = mapped_column(String(32), index=True, default="cron")
    count: Mapped[int] = mapped_column(Integer, default=0)
    sent: Mapped[int] = mapped_column(Integer, default=0)
    jobs_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class McpPairRecord(Base):
    """远程 MCP 配对码。明文只出现在生成时的 URL 里，库里只留哈希。"""

    __tablename__ = "mcp_pairs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, default="")
    session_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class FleetNodeRecord(Base):
    """云端协调器上的设备连接器。令牌只存哈希。"""

    __tablename__ = "fleet_nodes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    token_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    runtimes_json: Mapped[str] = mapped_column(Text, default="[]")
    hostname: Mapped[str] = mapped_column(String(128), default="")
    platform: Mapped[str] = mapped_column(String(64), default="")
    mode: Mapped[str] = mapped_column(String(16), default="plugin")
    webhook_url: Mapped[str] = mapped_column(Text, default="")
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    bound: Mapped[int] = mapped_column(Integer, default=0)
    agents_json: Mapped[str] = mapped_column(Text, default="[]")
    seen_json: Mapped[str] = mapped_column(Text, default="[]")
    signals_json: Mapped[str] = mapped_column(Text, default="[]")
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    load: Mapped[float | None] = mapped_column(Float, nullable=True)
    handshake_state: Mapped[str] = mapped_column(String(16), default="")
    handshake_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    handshake_challenge: Mapped[str] = mapped_column(String(64), default="")
    handshake_expires: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class AntRuleRecord(Base):
    """云端 Ant：某个已登记智能体是否参与分派，以及何时优先。"""

    __tablename__ = "ant_rules"

    id: Mapped[str] = mapped_column(String(256), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    runtime: Mapped[str] = mapped_column(String(32), default="")
    agent_id: Mapped[str] = mapped_column(String(128), default="")
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    when_text: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[int] = mapped_column(Integer, default=5)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class AntPolicyRecord(Base):
    """一台设备的分派策略：先对角色，或只派给 main。"""

    __tablename__ = "ant_policies"

    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy: Mapped[str] = mapped_column(String(32), default="role_first")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class KnowledgeRecord(Base):
    """知识条目。kind 保留旧卡片；layer/facet 是 Personal Wiki 坐标。"""

    __tablename__ = "knowledge_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True, default="archive")
    layer: Mapped[str] = mapped_column(String(16), index=True, default="")
    facet: Mapped[str] = mapped_column(String(32), index=True, default="")
    source_type: Mapped[str] = mapped_column(String(32), index=True, default="task")
    source_id: Mapped[str] = mapped_column(String(256), index=True, default="")
    runtime: Mapped[str] = mapped_column(String(32), index=True, default="")
    agent_id: Mapped[str] = mapped_column(String(128), index=True, default="")
    session_id: Mapped[str] = mapped_column(String(128), index=True, default="")
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    title: Mapped[str] = mapped_column(String(256), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    embedding_json: Mapped[str] = mapped_column(Text, default="")
    availability: Mapped[str] = mapped_column(String(16), default="")
    node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    access_scope: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class SkillRecord(Base):
    """自挖掘技能账本。正文在运行时 SKILL.md，这里只存状态和用量。"""

    __tablename__ = "skill_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), index=True)
    runtime: Mapped[str] = mapped_column(String(32), index=True, default="openclaw")
    description: Mapped[str] = mapped_column(Text, default="")
    trigger_keywords: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), index=True, default="draft")
    skill_class: Mapped[str] = mapped_column(String(16), default="flow")
    source_task: Mapped[str] = mapped_column(String(64), default="")
    source_session: Mapped[str] = mapped_column(String(128), default="")
    wiki_ref: Mapped[str] = mapped_column(String(64), default="")
    capture_id: Mapped[str] = mapped_column(String(64), default="")
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    success_rate: Mapped[float] = mapped_column(Float, default=0.0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding_json: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ExecutionRecord(Base):
    """某次运行尝试。本地任务和跨端委托各写一行，断网补传不增加 attempt。"""

    __tablename__ = "executions"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_executions_dedupe"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    owner_center_id: Mapped[str] = mapped_column(String(64), default="")
    delegation_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    dedupe_key: Mapped[str] = mapped_column(String(96), default="")
    status: Mapped[str] = mapped_column(String(32), index=True, default="accepted")
    runtime: Mapped[str] = mapped_column(String(32), default="")
    agent_id: Mapped[str] = mapped_column(String(128), default="")
    handle_kind: Mapped[str] = mapped_column(String(32), default="")
    handle_token: Mapped[str] = mapped_column(String(128), default="")
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    external_write: Mapped[int] = mapped_column(Integer, default=0)
    cancel_ack_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 租约与投递：generation fencing；ACK 三分 received/applied/result_persisted
    assignment_generation: Mapped[int] = mapped_column(Integer, default=1)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivery_ack: Mapped[str] = mapped_column(String(32), default="")
    work_item_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class DelegationRecord(Base):
    """路由中心上的一次子步骤委托。重投不改变 delegation_id。"""

    __tablename__ = "delegations"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_delegations_idem"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    target_node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    idempotency_key: Mapped[str] = mapped_column(String(128), default="")
    payload_hash: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    auth_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    delivery_status: Mapped[str] = mapped_column(String(32), default="pending")
    parent_task_ref: Mapped[str] = mapped_column(String(80), default="")
    root_task_ref: Mapped[str] = mapped_column(String(80), default="")
    trace_id: Mapped[str] = mapped_column(String(64), default="")
    depth: Mapped[int] = mapped_column(Integer, default=1)
    ancestor_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class InboxRecord(Base):
    __tablename__ = "inbox"
    __table_args__ = (UniqueConstraint("message_id", name="uq_inbox_message"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(64), default="")
    source_node_id: Mapped[str] = mapped_column(String(64), default="")
    message_type: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    acked: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TurnRequestRecord(Base):
    __tablename__ = "turn_requests"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str] = mapped_column(String(36), default="")
    response: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OutboxRecord(Base):
    __tablename__ = "outbox"
    next_attempt: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    __table_args__ = (UniqueConstraint("message_id", name="uq_outbox_message"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(64), default="")
    target_center_id: Mapped[str] = mapped_column(String(64), default="")
    message_type: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    acked: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ExpertOutcomeRecord(Base):
    """One factual assessment per child, committed with the final review."""

    __tablename__ = "super_ai_expert_outcomes"

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    runtime: Mapped[str] = mapped_column(String(32))
    agent_id: Mapped[str] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ConsultationRecord(Base):
    """A bounded SuperAI review and the reserved IDs of its specialist tasks."""

    __tablename__ = "super_ai_consultations"

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True)
    members_json: Mapped[str] = mapped_column(Text)
    deadline: Mapped[datetime] = mapped_column(DateTime, index=True)
    ready: Mapped[bool] = mapped_column(default=False)
    cleanup_pending: Mapped[bool] = mapped_column(default=False)
    summarize_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SuperAiFollowupRecord(Base):
    """Durable subscription from a SuperAI turn to its task outcome."""

    __tablename__ = "super_ai_followups"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), index=True)
    payload_json: Mapped[str] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class CommandAckRecord(Base):
    """节点对一条命令的持久化确认。重放同一键返回同一结果。"""

    __tablename__ = "command_acks"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_command_ack"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), default="")
    node_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    delegation_id: Mapped[str] = mapped_column(String(36), default="")
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class EnrollmentVoucherRecord(Base):
    __tablename__ = "enrollment_vouchers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    role: Mapped[str] = mapped_column(String(32), default="edge")
    uses_left: Mapped[int] = mapped_column(Integer, default=1)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class NodeCredentialRecord(Base):
    __tablename__ = "node_credentials"

    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    role: Mapped[str] = mapped_column(String(32), default="full")
    revoked: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WorkspaceLinkRecord(Base):
    __tablename__ = "workspace_links"
    __table_args__ = (
        UniqueConstraint(
            "local_workspace_id",
            "remote_center_id",
            "remote_workspace_id",
            name="uq_workspace_link",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    local_workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    remote_center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    remote_workspace_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ConfirmationRecord(Base):
    __tablename__ = "confirmations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    subject_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    session_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    target_json: Mapped[str] = mapped_column(Text, default="{}")
    scope: Mapped[str] = mapped_column(String(64), default="local")
    task_id: Mapped[str] = mapped_column(String(36), default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DeviceTaskLinkRecord(Base):
    """对话设备只能读取自己会话里产生的任务。"""

    __tablename__ = "device_task_links"
    __table_args__ = (UniqueConstraint("device_id", "task_id", name="uq_device_task"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    session_id: Mapped[str] = mapped_column(String(64), default="")
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DevicePairRecord(Base):
    """对话终端的一次性绑定。短码给人输入，轮询密文只给发起的那台设备。"""

    __tablename__ = "device_pairs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    name: Mapped[str] = mapped_column(String(128), default="")
    platform: Mapped[str] = mapped_column(String(32), default="esp32")
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, default="")
    poll_secret_hash: Mapped[str] = mapped_column(String(64), default="")
    device_token: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DeviceRecord(Base):
    """物理设备。可同时挂接执行 Node 与语音 Channel。"""

    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    platform: Mapped[str] = mapped_column(String(64), default="")
    owner_center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ChannelRecord(Base):
    """交互通道（voice/desktop）。令牌只存哈希；不领执行任务。"""

    __tablename__ = "channels"
    __table_args__ = (UniqueConstraint("device_id", "kind", name="uq_channel_device_kind"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    kind: Mapped[str] = mapped_column(String(16), index=True, default="voice")
    name: Mapped[str] = mapped_column(String(128), default="")
    platform: Mapped[str] = mapped_column(String(64), default="esp32")
    token_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ConversationRecord(Base):
    """跨端可续接的业务会话。"""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    owner_center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    title: Mapped[str] = mapped_column(String(256), default="")
    active_work_item_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ConversationMessageRecord(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "idempotency_key",
            name="uq_conversation_idem",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    role: Mapped[str] = mapped_column(String(16), default="user")
    content: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[str] = mapped_column(String(64), default="")
    channel: Mapped[str] = mapped_column(String(16), default="")
    work_item_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    idempotency_key: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TriggerRecord(Base):
    """环境事件落盘；同键去重。"""

    __tablename__ = "source_triggers"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "workspace_id",
            "source",
            "external_event_id",
            name="uq_trigger_external",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    source: Mapped[str] = mapped_column(String(64), default="")
    external_event_id: Mapped[str] = mapped_column(String(128), default="")
    kind: Mapped[str] = mapped_column(String(32), default="message")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    conversation_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WorkItemRecord(Base):
    """长期工作主线；TaskRecord 仍是执行请求。"""

    __tablename__ = "work_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    conversation_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    title: Mapped[str] = mapped_column(String(256), default="")
    goal: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), index=True, default="ready")
    wait_reason: Mapped[str] = mapped_column(String(64), default="")
    requirement_revision: Mapped[int] = mapped_column(Integer, default=1)
    state_version: Mapped[int] = mapped_column(Integer, default=1)
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    accepted_artifact_id: Mapped[str] = mapped_column(String(36), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class AttentionRecord(Base):
    """需要用户回答、审阅或核实的持久待办。"""

    __tablename__ = "attention_items"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_attention_dedupe"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), default="")
    kind: Mapped[str] = mapped_column(String(32), index=True, default="")
    work_item_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    task_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    execution_id: Mapped[str] = mapped_column(String(36), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), index=True, default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MandateRecord(Base):
    """工作级授权快照。"""

    __tablename__ = "mandates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    work_item_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    issued_by: Mapped[str] = mapped_column(String(64), default="")
    scope_json: Mapped[str] = mapped_column(Text, default="{}")
    permitted_actions: Mapped[str] = mapped_column(Text, default="[]")
    budget_json: Mapped[str] = mapped_column(Text, default="{}")
    policy_version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="active")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ClientSessionRecord(Base):
    """Center/Client Session：对话身份，不可领取执行任务。"""

    __tablename__ = "client_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    center_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    workspace_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    device_id: Mapped[str] = mapped_column(String(64), default="")
    token_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    scopes_json: Mapped[str] = mapped_column(Text, default='["super_ai.turn"]')
    revoked: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class HardwareCommandRecord(Base):
    """带有效期的硬件指令；过期/重复拒绝。"""

    __tablename__ = "hardware_commands"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_hw_cmd_idem"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    command: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    idempotency_key: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), default="queued")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    policy_version: Mapped[int] = mapped_column(Integer, default=0)
    actor: Mapped[str] = mapped_column(String(32), default="")
    target_credential: Mapped[str] = mapped_column(String(64), default="")
    result_json: Mapped[str] = mapped_column(Text, default="")


_engine = None
_session_factory = None

_MIGRATIONS: list[tuple[str, str, str]] = [
    ("super_ai_consultations", "cleanup_pending", "INTEGER NOT NULL DEFAULT 0"),
    ("outbox", "next_attempt", "DATETIME"),
    ("outbox", "last_error", "TEXT DEFAULT ''"),
    ("hardware_commands", "policy_version", "INTEGER NOT NULL DEFAULT 0"),
    ("hardware_commands", "actor", "VARCHAR(32) NOT NULL DEFAULT ''"),
    ("hardware_commands", "target_credential", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("hardware_commands", "result_json", "TEXT NOT NULL DEFAULT ''"),
    ("tasks", "project_id", "VARCHAR(64) DEFAULT ''"),
    ("tasks", "workspace_id", "VARCHAR(64) DEFAULT ''"),
    ("tasks", "start_date", "VARCHAR(16) DEFAULT ''"),
    ("tasks", "due_date", "VARCHAR(16) DEFAULT ''"),
    ("tasks", "runtime", "VARCHAR(32) DEFAULT 'openclaw'"),
    ("projects", "workspace_id", "VARCHAR(64) DEFAULT ''"),
    ("projects", "lead_type", "VARCHAR(32) DEFAULT ''"),
    ("projects", "lead_id", "VARCHAR(128) DEFAULT ''"),
    ("projects", "resource_count", "INTEGER DEFAULT 0"),
    ("autopilots", "hermes_id", "VARCHAR(64) DEFAULT ''"),
    ("autopilots", "runtime", "VARCHAR(32) DEFAULT 'openclaw'"),
    ("knowledge_entries", "embedding_json", "TEXT DEFAULT ''"),
    ("knowledge_entries", "kind", "VARCHAR(32) DEFAULT 'archive'"),
    ("knowledge_entries", "workspace_id", "VARCHAR(64) DEFAULT ''"),
    ("knowledge_entries", "tags_json", "TEXT DEFAULT '[]'"),
    ("knowledge_entries", "payload_json", "TEXT DEFAULT '{}'"),
    ("tasks", "node_id", "VARCHAR(64) DEFAULT ''"),
    ("fleet_nodes", "bound", "INTEGER DEFAULT 0"),
    ("fleet_nodes", "agents_json", "TEXT DEFAULT '[]'"),
    ("fleet_nodes", "seen_json", "TEXT DEFAULT '[]'"),
    ("fleet_nodes", "workspace_id", "VARCHAR(64) DEFAULT ''"),
    ("fleet_nodes", "handshake_state", "VARCHAR(16) DEFAULT ''"),
    ("fleet_nodes", "handshake_at", "DATETIME"),
    ("fleet_nodes", "handshake_challenge", "VARCHAR(64) DEFAULT ''"),
    ("fleet_nodes", "handshake_expires", "DATETIME"),
    ("knowledge_entries", "layer", "VARCHAR(16) DEFAULT ''"),
    ("knowledge_entries", "facet", "VARCHAR(32) DEFAULT ''"),
    ("tasks", "owner_center_id", "VARCHAR(64) DEFAULT ''"),
    ("tasks", "origin", "VARCHAR(32) DEFAULT 'local'"),
    ("tasks", "visibility", "VARCHAR(32) DEFAULT 'private'"),
    ("tasks", "lifecycle_status", "VARCHAR(32) DEFAULT ''"),
    ("tasks", "cancel_requested_at", "DATETIME"),
    ("tasks", "revision", "INTEGER DEFAULT 0"),
    ("executions", "assignment_generation", "INTEGER DEFAULT 1"),
    ("executions", "lease_expires_at", "DATETIME"),
    ("executions", "delivery_ack", "VARCHAR(32) DEFAULT ''"),
    ("executions", "work_item_id", "VARCHAR(36) DEFAULT ''"),
    ("knowledge_entries", "availability", "VARCHAR(16) DEFAULT ''"),
    ("knowledge_entries", "node_id", "VARCHAR(64) DEFAULT ''"),
    ("knowledge_entries", "access_scope", "VARCHAR(64) DEFAULT ''"),
    ("work_items", "owner_center_id", "VARCHAR(64) DEFAULT ''"),
    ("work_items", "status", "VARCHAR(32) DEFAULT 'ready'"),
    ("work_items", "wait_reason", "VARCHAR(64) DEFAULT ''"),
    ("work_items", "requirement_revision", "INTEGER DEFAULT 1"),
    ("work_items", "task_id", "VARCHAR(36) DEFAULT ''"),
    ("work_items", "accepted_artifact_id", "VARCHAR(36) DEFAULT ''"),
]


def init_db(database_url: str) -> None:
    global _engine, _session_factory
    _engine = create_async_engine(database_url, echo=False)
    _session_factory = async_sessionmaker(_engine, class_=AsyncSession, expire_on_commit=False)


async def _table_columns(conn, table: str) -> set[str]:
    from sqlalchemy import text

    result = await conn.execute(text(f"PRAGMA table_info({table})"))
    return {row[1] for row in result.fetchall()}


async def _migrate_legacy_work_items(conn) -> None:
    """旧 work_items（state/owner_id/…）重建为当前模型列名，并尽量保留行。"""
    from sqlalchemy import text

    exists = (
        await conn.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_items'")
        )
    ).fetchone()
    if not exists:
        return
    cols = await _table_columns(conn, "work_items")
    legacy = ("state" in cols or "owner_id" in cols) and (
        "status" not in cols or "owner_center_id" not in cols
    )
    if not legacy:
        return

    await conn.execute(
        text(
            """
            CREATE TABLE work_items__new (
                id VARCHAR(36) PRIMARY KEY,
                owner_center_id VARCHAR(64) DEFAULT '',
                workspace_id VARCHAR(64) DEFAULT '',
                conversation_id VARCHAR(64) DEFAULT '',
                title VARCHAR(256) DEFAULT '',
                goal TEXT DEFAULT '',
                status VARCHAR(32) DEFAULT 'ready',
                wait_reason VARCHAR(64) DEFAULT '',
                requirement_revision INTEGER DEFAULT 1,
                state_version INTEGER DEFAULT 1,
                task_id VARCHAR(36) DEFAULT '',
                accepted_artifact_id VARCHAR(36) DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    # 列可能缺失时用表达式兜底
    state_expr = "state" if "state" in cols else "'ready'"
    wait_expr = "waiting_reason" if "waiting_reason" in cols else "''"
    rev_expr = "requirements_revision" if "requirements_revision" in cols else "1"
    ver_expr = "state_version" if "state_version" in cols else "1"
    await conn.execute(
        text(
            f"""
            INSERT INTO work_items__new (
                id, owner_center_id, workspace_id, conversation_id, title, goal,
                status, wait_reason, requirement_revision, state_version,
                task_id, accepted_artifact_id, created_at, updated_at
            )
            SELECT
                id, '', workspace_id, conversation_id, title, goal,
                COALESCE({state_expr}, 'ready'),
                COALESCE({wait_expr}, ''),
                COALESCE({rev_expr}, 1),
                COALESCE({ver_expr}, 1),
                '', '', created_at, updated_at
            FROM work_items
            """
        )
    )
    await conn.execute(text("DROP TABLE work_items"))
    await conn.execute(text("ALTER TABLE work_items__new RENAME TO work_items"))
    await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_items_workspace_id ON work_items (workspace_id)"))
    await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_items_status ON work_items (status)"))
    await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_items_conversation_id ON work_items (conversation_id)"))
    await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_items_owner_center_id ON work_items (owner_center_id)"))
    await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_work_items_task_id ON work_items (task_id)"))


async def _migrate_columns(conn) -> None:
    """轻量迁移：为已有 SQLite 库补列；必要时重建旧 work_items。"""
    from sqlalchemy import text

    await _migrate_legacy_work_items(conn)

    async def has_column(table: str, column: str) -> bool:
        return column in await _table_columns(conn, table)

    async def table_exists(table: str) -> bool:
        row = (
            await conn.execute(
                text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:t"),
                {"t": table},
            )
        ).fetchone()
        return row is not None

    for table, column, ddl in _MIGRATIONS:
        if not await table_exists(table):
            continue
        if not await has_column(table, column):
            await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


async def create_tables() -> None:
    if _engine is None:
        raise RuntimeError("Database not initialized")
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _migrate_columns(conn)


async def backfill_task_owners(center_id: str) -> int:
    """历史任务归到当前这个库所在的中心。可重复执行。"""
    from sqlalchemy import text

    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(
            text(
                "UPDATE tasks SET owner_center_id = :center "
                "WHERE owner_center_id IS NULL OR owner_center_id = ''"
            ),
            {"center": center_id},
        )
        await session.commit()
        return int(result.rowcount or 0)


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("Database not initialized")
    return _session_factory
