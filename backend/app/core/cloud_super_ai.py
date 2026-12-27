"""非云端入口把超级AI 转到云端。本机只在自己就是云端协调器时本地处理。"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import Settings
from app.core import client_session as client_svc
from app.core import fleet as fleet_service
from app.core.identity import load_or_create_identity

logger = logging.getLogger(__name__)

NO_CLOUD = "超级AI 只对接云端。请先在多端页绑定云端。"
CLOUD_DOWN = "云端超级AI 暂时不可达。本地任务台仍可建单；超级AI 需云端在线。"


class CloudSuperAiError(Exception):
    def __init__(self, detail: str, status_code: int = 503):
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


def configured_cloud_url(settings: Settings) -> str:
    """已保存的多端地址优先；读文件失败时不回落到本机超级AI。"""
    try:
        return fleet_service.displayed_cloud_url(settings.fleet_cloud_url or "")
    except Exception:
        logger.exception("cloud super_ai cloud_url unreadable")
        return (settings.fleet_cloud_url or "").strip()


def hosts_cloud_super_ai(settings: Settings) -> bool:
    """只有云端协调器，或云端地址指向本进程时，才在本地跑超级AI。"""
    if settings.normalized_profile() == "cloud":
        return True
    raw = configured_cloud_url(settings)
    if not raw:
        return False
    try:
        url = fleet_service.normalize_cloud_url(raw)
    except fleet_service.FleetError:
        return False
    return fleet_service.is_self_cloud(url)


def relays_super_ai(settings: Settings) -> bool:
    return not hosts_cloud_super_ai(settings)


async def remote_cloud_target(settings: Settings, workspace_id: str = "") -> dict[str, Any] | None:
    """返回需转发的云端地址。本机即云端时 None；未配置云端则拒绝。"""
    del workspace_id
    if hosts_cloud_super_ai(settings):
        return None
    raw = configured_cloud_url(settings)
    if not raw:
        raise CloudSuperAiError(NO_CLOUD, 503)
    try:
        url = fleet_service.normalize_cloud_url(raw).rstrip("/")
    except fleet_service.FleetError as exc:
        raise CloudSuperAiError(str(exc), 503) from exc
    return {"cloud_url": url}


async def ensure_client_session(settings: Settings, *, cloud_url: str, workspace_id: str = "") -> dict:
    """确保本机持有对云端的 Client Session；必要时用 enroll_token 注册。"""
    saved = client_svc.load_local_client_session() or {}
    token = str(saved.get("client_token") or "")
    same_cloud = str(saved.get("cloud_url") or "").rstrip("/") == cloud_url.rstrip("/")
    if token and same_cloud:
        return saved
    enroll_token = (settings.fleet_enroll_token or "").strip()
    if not enroll_token:
        raise CloudSuperAiError("未配置 FLEET_ENROLL_TOKEN，无法向云端注册 Client Session", 503)
    ident = load_or_create_identity(settings.normalized_profile())
    payload = {
        "enroll_token": enroll_token,
        "center_id": ident.center_id,
        "client_id": ident.center_id,
        "workspace_id": workspace_id or "cyber",
        "device_id": ident.node_id,
        "protocol_version": 2,
    }
    url = cloud_url.rstrip("/") + "/api/v2/clients/enroll"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, json=payload)
    except httpx.HTTPError as exc:
        logger.warning("client enroll transport failed cloud=%s err=%s", cloud_url, exc)
        raise CloudSuperAiError(f"云端不可达：{exc}", 503) from exc
    if resp.status_code >= 400:
        logger.warning(
            "client enroll rejected cloud=%s status=%s body=%s",
            cloud_url,
            resp.status_code,
            (resp.text or "")[:200],
        )
        raise CloudSuperAiError(
            f"云端 Client Session 注册失败（{resp.status_code}）",
            503 if resp.status_code >= 500 else resp.status_code,
        )
    data = resp.json()
    stored = {
        "cloud_url": cloud_url,
        "client_token": data.get("client_token") or "",
        "client_id": data.get("client_id") or ident.center_id,
        "session_id": data.get("session_id") or "",
        "center_id": data.get("center_id") or ident.center_id,
        "workspace_id": data.get("workspace_id") or workspace_id or "cyber",
        "expires_at": data.get("expires_at") or "",
    }
    if not stored["client_token"]:
        raise CloudSuperAiError("云端未返回 client_token", 503)
    client_svc.save_local_client_session(stored)
    return stored


async def _require_remote(settings: Settings, workspace_id: str = "") -> str:
    target = await remote_cloud_target(settings, workspace_id=workspace_id)
    if target is None:
        raise CloudSuperAiError("not_remote", 404)
    return str(target["cloud_url"])


async def _client_request(
    settings: Settings,
    method: str,
    path: str,
    *,
    workspace_id: str = "",
    json_body: dict[str, Any] | None = None,
    timeout: float = 90.0,
) -> Any:
    cloud_url = await _require_remote(settings, workspace_id=workspace_id)
    session = await ensure_client_session(
        settings, cloud_url=cloud_url, workspace_id=workspace_id or "cyber"
    )
    url = cloud_url.rstrip("/") + path
    headers = {"X-Client-Token": session["client_token"], "Content-Type": "application/json"}

    async def once() -> httpx.Response:
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.request(method, url, json=json_body, headers=headers)

    try:
        resp = await once()
    except httpx.HTTPError as exc:
        logger.warning("cloud super_ai transport failed cloud=%s path=%s err=%s", cloud_url, path, exc)
        raise CloudSuperAiError(CLOUD_DOWN, 503) from exc
    if resp.status_code == 401:
        client_svc.clear_local_client_session()
        session = await ensure_client_session(
            settings, cloud_url=cloud_url, workspace_id=workspace_id or "cyber"
        )
        headers["X-Client-Token"] = session["client_token"]
        try:
            resp = await once()
        except httpx.HTTPError as exc:
            raise CloudSuperAiError(CLOUD_DOWN, 503) from exc
    if resp.status_code >= 400:
        detail = (resp.text or "")[:300]
        logger.warning("cloud super_ai rejected path=%s status=%s body=%s", path, resp.status_code, detail)
        raise CloudSuperAiError(
            "云端超级AI 拒绝请求。请检查 Client Session 或稍后再试。",
            resp.status_code if resp.status_code < 500 else 503,
        )
    if resp.status_code == 204 or not resp.content:
        return {}
    return resp.json()


async def forward_turn(
    settings: Settings,
    body: dict[str, Any],
    *,
    workspace_id: str = "",
) -> dict[str, Any]:
    data = await _client_request(
        settings,
        "POST",
        "/api/super-ai/client/turn",
        workspace_id=workspace_id or str(body.get("workspace_slug") or "cyber"),
        json_body=body,
        timeout=90.0,
    )
    if not isinstance(data, dict):
        raise CloudSuperAiError("云端超级AI 返回的不是对象", 503)
    logger.info(
        "cloud turn forwarded cloud=%s run_id=%s intent=%s task_id=%s",
        configured_cloud_url(settings),
        data.get("run_id") or "-",
        data.get("intent") or "-",
        data.get("task_id") or "-",
    )
    return data


async def forward_turns(settings: Settings, *, workspace_id: str = "") -> list[dict[str, Any]]:
    """取云端上的超级AI 会话（含 ESP32）。"""
    data = await _client_request(
        settings,
        "GET",
        "/api/super-ai/client/turns",
        workspace_id=workspace_id,
        timeout=15.0,
    )
    if not isinstance(data, list):
        return []
    logger.info("cloud turns fetched cloud=%s count=%s", configured_cloud_url(settings), len(data))
    return data


async def forward_session(settings: Settings, session_id: str) -> dict[str, Any]:
    data = await _client_request(
        settings,
        "GET",
        f"/api/super-ai/client/session/{session_id}",
        timeout=15.0,
    )
    if not isinstance(data, dict):
        raise CloudSuperAiError("云端超级AI 会话返回的不是对象", 503)
    return data


async def _device_request(
    settings: Settings,
    method: str,
    path: str,
    token: str,
    *,
    json_body: dict[str, Any] | None = None,
    timeout: float = 90.0,
) -> Any:
    cloud_url = await _require_remote(settings)
    url = cloud_url.rstrip("/") + path
    headers = {"X-Device-Token": token, "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, url, json=json_body, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("cloud device super_ai transport failed cloud=%s path=%s err=%s", cloud_url, path, exc)
        raise CloudSuperAiError(CLOUD_DOWN, 503) from exc
    if resp.status_code >= 400:
        detail = (resp.text or "")[:300]
        logger.warning("cloud device super_ai rejected path=%s status=%s body=%s", path, resp.status_code, detail)
        raise CloudSuperAiError(
            detail or "云端超级AI 拒绝设备请求。",
            resp.status_code if resp.status_code < 500 else 503,
        )
    if resp.status_code == 204 or not resp.content:
        return {}
    return resp.json()


async def forward_device_turn(settings: Settings, token: str, body: dict[str, Any]) -> dict[str, Any]:
    data = await _device_request(
        settings,
        "POST",
        "/api/super-ai/device/turn",
        token,
        json_body=body,
        timeout=90.0,
    )
    if not isinstance(data, dict):
        raise CloudSuperAiError("云端超级AI 返回的不是对象", 503)
    logger.info(
        "cloud device turn forwarded run_id=%s intent=%s task_id=%s",
        data.get("run_id") or "-",
        data.get("intent") or "-",
        data.get("task_id") or "-",
    )
    return data


async def forward_device_task(settings: Settings, token: str, task_id: str) -> dict[str, Any]:
    data = await _device_request(
        settings,
        "GET",
        f"/api/super-ai/device/tasks/{task_id}",
        token,
        timeout=15.0,
    )
    if not isinstance(data, dict):
        raise CloudSuperAiError("云端超级AI 任务返回的不是对象", 503)
    return data
