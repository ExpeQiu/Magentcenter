"""Ant：云端控制台。登记全部智能体，并维护分派规则。"""

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.core import ant as ant_service

router = APIRouter(prefix="/api/ant", tags=["ant"])


class RuleBody(BaseModel):
    node_id: str
    runtime: str
    agent_id: str
    enabled: bool = True
    when_text: str = ""
    priority: int = Field(default=5, ge=1, le=9)


class PolicyBody(BaseModel):
    node_id: str
    strategy: str


@router.get("/charter")
async def get_charter(
    runtime: str = Query(""),
    agent_id: str = Query(""),
) -> dict:
    try:
        return ant_service.read_charter(runtime, agent_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/catalog")
async def get_catalog(
    request: Request,
    workspace_id: str = Query(""),
) -> dict:
    del request
    return await ant_service.catalog(workspace_id)


@router.put("/rules")
async def put_rule(body: RuleBody) -> dict:
    try:
        return await ant_service.save_rule(
            node_id=body.node_id,
            runtime=body.runtime,
            agent_id=body.agent_id,
            enabled=body.enabled,
            when_text=body.when_text,
            priority=body.priority,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/policies")
async def put_policy(body: PolicyBody) -> dict:
    try:
        return await ant_service.save_policy(node_id=body.node_id, strategy=body.strategy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
