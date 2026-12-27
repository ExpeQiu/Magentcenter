"""超级AI 对话入口。网页与 ESP32 走同一条意图管道。"""

import logging

from fastapi import APIRouter, Header, HTTPException, Request

from app.core.device_channel import (
    DeviceAuthError,
    DevicePairError,
    claim_device_pair,
    device_task,
    device_turn,
    enroll_device,
    poll_device_pair,
    start_device_pair,
)
from app.core.fleet import FleetAuthError, FleetError
from app.core.super_ai import handle_turn
from app.core import super_ai_llm
from app.models.schemas import (
    DeviceEnrollRequest,
    DeviceEnrollResponse,
    DevicePairClaimRequest,
    DevicePairClaimResponse,
    DevicePairStartRequest,
    DevicePairStartResponse,
    DevicePairStatusRequest,
    DevicePairStatusResponse,
    DeviceTaskResponse,
    DeviceTurnRequest,
    SuperAiProviderUpdate,
    SuperAiTurnCard,
    SuperAiTurnRequest,
    SuperAiTurnResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/super-ai", tags=["super-ai"])


def _cloud_http(exc: Exception) -> HTTPException:
    from app.core.cloud_super_ai import CloudSuperAiError

    if isinstance(exc, CloudSuperAiError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    raise exc


@router.get("/turns", response_model=list[SuperAiTurnCard])
async def list_turns(request: Request) -> list[SuperAiTurnCard]:
    """网页右侧卡片。非云端只展示云端超级AI 会话。"""
    settings = request.app.state.settings
    from app.core.cloud_super_ai import CloudSuperAiError, forward_turns, relays_super_ai
    from app.core.super_ai_feed import turn_cards

    if relays_super_ai(settings):
        try:
            remote_raw = await forward_turns(settings)
        except CloudSuperAiError as exc:
            raise _cloud_http(exc) from exc
        remote: list[SuperAiTurnCard] = []
        for row in remote_raw:
            if isinstance(row, dict):
                remote.append(SuperAiTurnCard(**row))
        return remote
    return await turn_cards(profile=settings.normalized_profile())


@router.get("/client/turns", response_model=list[SuperAiTurnCard])
async def client_turns(
    request: Request,
    x_client_token: str = Header(default=""),
) -> list[SuperAiTurnCard]:
    from app.core.client_session import ClientSessionError, authenticate
    from app.core.super_ai_feed import turn_cards

    try:
        await authenticate(x_client_token)
    except ClientSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    settings = request.app.state.settings
    return await turn_cards(profile=settings.normalized_profile())


@router.get("/provider")
async def get_provider(request: Request) -> dict:
    settings = request.app.state.settings
    from app.core.cloud_super_ai import relays_super_ai

    if relays_super_ai(settings):
        return {
            "base_url": "",
            "model": "",
            "api_key_set": False,
            "mock": False,
            "hosted_on": "cloud",
        }
    return super_ai_llm.public_provider()


@router.put("/provider")
async def put_provider(req: SuperAiProviderUpdate, request: Request) -> dict:
    settings = request.app.state.settings
    from app.core.cloud_super_ai import relays_super_ai

    if relays_super_ai(settings):
        raise HTTPException(status_code=503, detail="超级AI 模型只在云端设置。")
    return super_ai_llm.save_provider(
        base_url=req.base_url,
        model=req.model,
        api_key=req.api_key,
    )


@router.get("/session/{session_id}")
async def session_history(session_id: str, request: Request) -> dict:
    settings = request.app.state.settings
    from app.core.cloud_super_ai import CloudSuperAiError, forward_session, relays_super_ai
    from app.core import super_ai_session as sessions

    if relays_super_ai(settings):
        try:
            return await forward_session(settings, session_id)
        except CloudSuperAiError as exc:
            raise _cloud_http(exc) from exc
    items = await sessions.recent(session_id)
    return {"session_id": session_id, "messages": items}


@router.post("/turn", response_model=SuperAiTurnResponse)
async def turn(req: SuperAiTurnRequest, request: Request) -> SuperAiTurnResponse:
    """网页入口。非云端一律转发云端超级AI；本机即云端时本地处理。"""
    settings = request.app.state.settings
    from app.core.cloud_super_ai import CloudSuperAiError, forward_turn, relays_super_ai

    if relays_super_ai(settings):
        body = req.model_dump()
        try:
            data = await forward_turn(settings, body, workspace_id=req.workspace_slug or "cyber")
        except CloudSuperAiError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        result = SuperAiTurnResponse(**data)
        from app.core.chain import append_chain

        await append_chain(
            kind="turn",
            run_id=result.run_id,
            task_id=result.task_id,
            actor_id="console",
            channel="web_via_cloud",
            intent=result.intent,
            status=result.task_status,
            summary=req.text,
            detail={
                "service": result.service,
                "session_id": req.session_id,
                "dispatch": result.dispatch,
                "origin": "super_ai",
                "via": "cloud_client",
                "reply": result.reply,
            },
        )
        return result

    result = await handle_turn(
        req.text,
        request_id=req.request_id,
        workspace_slug=req.workspace_slug,
        pending=req.pending,
        last_href=req.last_href,
        registry=request.app.state.registry,
        task_manager=request.app.state.task_manager,
        monitor=request.app.state.monitor,
        confirmation_id=req.confirmation_id,
        session_id=req.session_id,
        channel="web",
        origin="super_ai",
    )
    return result


@router.post("/client/turn", response_model=SuperAiTurnResponse)
async def client_turn(
    req: SuperAiTurnRequest,
    request: Request,
    x_client_token: str = Header(default=""),
) -> SuperAiTurnResponse:
    """跨端 Client Session 调用云端超级AI。"""
    from app.core.client_session import ClientSessionError, authenticate

    try:
        principal = await authenticate(x_client_token)
    except ClientSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if "super_ai.turn" not in principal.scopes and "*" not in principal.scopes:
        raise HTTPException(status_code=403, detail="scope super_ai.turn required")
    if principal.workspace_id and req.workspace_slug and principal.workspace_id != req.workspace_slug:
        from app.core.workspaces import resolve_workspace_id

        if await resolve_workspace_id(req.workspace_slug) != principal.workspace_id:
            raise HTTPException(403, "客户端未绑定此工作区")
    result = await handle_turn(
        req.text,
        request_id=req.request_id,
        workspace_slug=req.workspace_slug or principal.workspace_id or "cyber",
        pending=req.pending,
        last_href=req.last_href,
        registry=request.app.state.registry,
        task_manager=request.app.state.task_manager,
        monitor=request.app.state.monitor,
        confirmation_id=req.confirmation_id,
        session_id=req.session_id or principal.session_id,
        subject_id=principal.client_id,
        channel="client",
        origin="super_ai",
        client_id=principal.client_id,
    )
    return result


@router.get("/client/session/{session_id}")
async def client_session_history(
    session_id: str,
    x_client_token: str = Header(default=""),
) -> dict:
    from app.core.client_session import ClientSessionError, authenticate
    from app.core import super_ai_session as sessions

    try:
        principal = await authenticate(x_client_token)
    except ClientSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if "super_ai.session" not in principal.scopes and "super_ai.turn" not in principal.scopes:
        raise HTTPException(status_code=403, detail="scope super_ai.session required")
    items = await sessions.recent(session_id)
    return {"session_id": session_id, "messages": items, "client_id": principal.client_id}


@router.get("/client/tasks/{task_id}")
async def client_task_status(
    task_id: str,
    request: Request,
    x_client_token: str = Header(default=""),
) -> dict:
    from app.core.client_session import ClientSessionError, authenticate

    try:
        principal = await authenticate(x_client_token)
    except ClientSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if "super_ai.task_read" not in principal.scopes and "super_ai.turn" not in principal.scopes:
        raise HTTPException(status_code=403, detail="scope super_ai.task_read required")
    task = await request.app.state.task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    return {
        "id": task.id,
        "status": task.status,
        "lifecycle_status": task.lifecycle_status,
        "origin": getattr(task, "origin", "") or "",
        "owner_center_id": getattr(task, "owner_center_id", "") or "",
        "node_id": getattr(task, "node_id", "") or "",
        "output": (task.output or "")[:2000],
        "error": task.error or "",
        "client_id": principal.client_id,
    }


@router.post("/device/enroll", response_model=DeviceEnrollResponse)
async def device_enroll(req: DeviceEnrollRequest, request: Request) -> DeviceEnrollResponse:
    settings = request.app.state.settings
    try:
        enrolled = await enroll_device(
            enroll_token=req.enroll_token,
            expected_token=settings.fleet_enroll_token,
            device_id=req.device_id,
            name=req.name,
            platform=req.platform,
        )
    except FleetAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except FleetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DeviceEnrollResponse(**enrolled)


@router.post("/device/pair", response_model=DevicePairStartResponse)
async def device_pair_start(req: DevicePairStartRequest) -> DevicePairStartResponse:
    try:
        started = await start_device_pair(
            device_id=req.device_id,
            name=req.name,
            platform=req.platform,
        )
    except DevicePairError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FleetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DevicePairStartResponse(**started)


@router.post("/device/pair/status", response_model=DevicePairStatusResponse)
async def device_pair_status(req: DevicePairStatusRequest) -> DevicePairStatusResponse:
    try:
        status = await poll_device_pair(req.device_id, req.poll_secret)
    except DevicePairError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DeviceAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return DevicePairStatusResponse(**status)


@router.post("/device/pair/claim", response_model=DevicePairClaimResponse)
async def device_pair_claim(req: DevicePairClaimRequest) -> DevicePairClaimResponse:
    try:
        claimed = await claim_device_pair(req.code)
    except DevicePairError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FleetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DevicePairClaimResponse(**claimed)


@router.get("/device/firmware/check")
async def device_firmware_check(channel: str = "", current_version: str = "") -> dict:
    """设备空闲时会轮询。没有发布包就明确告诉它不用更新，避免 403 被当成失败后立刻重试。"""
    logger.info("firmware check channel=%s version=%s need=0", channel or "-", current_version or "-")
    return {
        "need_update": False,
        "version": current_version,
        "size": 0,
        "sha256": "",
        "channel": channel,
    }


@router.post("/device/firmware/report")
async def device_firmware_report(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = {}
    status = str(body.get("status") or "") if isinstance(body, dict) else ""
    version = str(body.get("version") or "") if isinstance(body, dict) else ""
    logger.info("firmware report status=%s version=%s", status or "-", version or "-")
    return {"ok": True}


@router.post("/device/turn", response_model=SuperAiTurnResponse)
async def device_say(
    req: DeviceTurnRequest,
    request: Request,
    x_device_token: str = Header(default=""),
) -> SuperAiTurnResponse:
    settings = request.app.state.settings
    from app.core.cloud_super_ai import CloudSuperAiError, forward_device_turn, relays_super_ai

    if relays_super_ai(settings):
        try:
            data = await forward_device_turn(settings, x_device_token, req.model_dump())
        except CloudSuperAiError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return SuperAiTurnResponse(**data)
    try:
        return await device_turn(
            x_device_token,
            req.text,
            request_id=req.request_id,
            workspace_slug=req.workspace_slug,
            pending=req.pending,
            registry=request.app.state.registry,
            task_manager=request.app.state.task_manager,
            monitor=request.app.state.monitor,
            channel=req.channel,
            confirmation_id=req.confirmation_id,
            session_id=req.session_id,
        )
    except DeviceAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.get("/device/tasks/{task_id}", response_model=DeviceTaskResponse)
async def device_task_result(
    task_id: str,
    request: Request,
    x_device_token: str = Header(default=""),
) -> DeviceTaskResponse:
    settings = request.app.state.settings
    from app.core.cloud_super_ai import CloudSuperAiError, forward_device_task, relays_super_ai

    if relays_super_ai(settings):
        try:
            spoken = await forward_device_task(settings, x_device_token, task_id)
        except CloudSuperAiError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return DeviceTaskResponse(**spoken)
    try:
        spoken = await device_task(x_device_token, task_id, request.app.state.task_manager)
    except DeviceAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if not spoken:
        raise HTTPException(status_code=404, detail="task not found")
    return DeviceTaskResponse(**spoken)
