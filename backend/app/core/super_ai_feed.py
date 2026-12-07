"""超级AI 最近一轮会话，供网页右侧卡片读取网页和设备开口。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.chain import recent_turns
from app.core.fleet import get_node
from app.models.db import ChannelRecord, get_session_factory
from app.models.schemas import SuperAiTurnCard

logger = logging.getLogger(__name__)


def _millis(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1000)


async def _device_face(device_id: str) -> tuple[str, str]:
    name = ""
    platform = ""
    if device_id:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(ChannelRecord)
                    .where(ChannelRecord.device_id == device_id)
                    .limit(1)
                )
            ).scalar_one_or_none()
        if row is not None:
            name = (row.name or "").strip()
            platform = (row.platform or "").strip().lower()
        if not name:
            node = await get_node(device_id)
            if node is not None:
                name = (node.name or "").strip()
                platform = platform or (node.platform or "").strip().lower()
    return name, platform


async def endpoint_name(channel: str, actor_id: str, *, profile: str) -> str:
    channel = (channel or "").strip().lower()
    profile = (profile or "").strip().lower()
    if channel == "feishu":
        return "飞书"
    if channel in ("voice", "desktop", "esp32", "client"):
        name, platform = await _device_face(actor_id)
        if name and name != actor_id:
            return name
        if channel == "client":
            return "本地PC"
        if platform == "esp32" or channel in ("voice", "esp32"):
            return "ESP32"
        return name or "智能硬件"
    if channel == "web" and profile == "cloud":
        return "云端"
    if channel in ("web", "web_via_cloud"):
        return "本地PC"
    if profile == "cloud":
        return "云端"
    return "本地PC"


async def turn_cards(*, profile: str, limit: int = 80) -> list[SuperAiTurnCard]:
    rows = await recent_turns(max(limit * 3, limit))
    chosen: dict[str, object] = {}
    order: list[str] = []
    for row in rows:
        key = row.run_id or str(row.id)
        prev = chosen.get(key)
        detail = row.detail if isinstance(row.detail, dict) else {}
        prev_reply = ""
        if prev is not None:
            prev_detail = prev.detail if isinstance(prev.detail, dict) else {}
            prev_reply = str(prev_detail.get("reply") or "")
        reply = str(detail.get("reply") or "")
        if prev is None:
            chosen[key] = row
            order.append(key)
        elif reply and (not prev_reply or detail.get("followup")):
            chosen[key] = row
    picked = [chosen[key] for key in order][-limit:]
    cards: list[SuperAiTurnCard] = []
    for row in picked:
        detail = row.detail if isinstance(row.detail, dict) else {}
        source = await endpoint_name(row.channel, row.actor_id, profile=profile)
        cards.append(
            SuperAiTurnCard(
                id=row.run_id or str(row.id),
                at=_millis(row.created_at),
                source=source,
                session_id=str(detail.get("session_id") or ""),
                request=row.summary or "",
                reply=str(detail.get("reply") or ""),
                service=str(detail.get("service") or ""),
                href=str(detail.get("href") or ""),
                task_id=row.task_id or "",
                task_status=row.status or "",
            )
        )
    logger.info("super_ai turns listed count=%s profile=%s", len(cards), profile or "-")
    return cards


def merge_cards(local: list[SuperAiTurnCard], remote: list[SuperAiTurnCard]) -> list[SuperAiTurnCard]:
    by_id: dict[str, SuperAiTurnCard] = {}
    for card in [*local, *remote]:
        current = by_id.get(card.id)
        terminal = {"completed", "failed", "cancelled", "timeout"}
        if current is None or (card.reply and not current.reply) or (
            card.task_status in terminal and current.task_status not in terminal
        ):
            by_id[card.id] = card
    return sorted(by_id.values(), key=lambda card: card.at)[-80:]
