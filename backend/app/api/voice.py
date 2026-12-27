"""ESP32 语音通道 ac.voice.v1。

设备令牌握手后：ac.hello → PCM → ac.end_utterance →
ac.stt / ac.reply / ac.tts_start + PCM + ac.tts_end / ac.turn_done。
令牌只记 set|empty，不写明文。
"""

from __future__ import annotations

import json
import logging
import math
import struct

import httpx
from fastapi import HTTPException, APIRouter, WebSocket, WebSocketDisconnect, WebSocketException
from pydantic import ValidationError

from app.config import get_settings
from app.core.access import AuthError, resolve_token
from app.core.device_channel import DeviceAuthError, device_turn
from app.models.schemas import SuperAiPending

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["voice"])

_SAMPLE_RATE = 16000
_MAX_PCM = _SAMPLE_RATE * 2 * 8
_TTS_CHUNK = 8000
_EMPTY_REPLY = "没有听清，请再说一次。"


def tone_pcm(ms: int = 180, rate: int = _SAMPLE_RATE, freq: float = 660.0) -> bytes:
    """没有独立 TTS 引擎时，用短促提示音把板子推进 SPEAK。"""
    count = max(1, rate * ms // 1000)
    frames = bytearray()
    for i in range(count):
        sample = int(6000 * math.sin(2 * math.pi * freq * i / rate))
        frames += struct.pack("<h", sample)
    return bytes(frames)


def _clip_pcm(buf: bytearray, chunk: bytes) -> None:
    room = _MAX_PCM - len(buf)
    if room <= 0:
        return
    buf.extend(chunk[:room])


async def _device_principal(websocket: WebSocket):
    header = (websocket.headers.get("x-device-token") or "").strip()
    query = (websocket.query_params.get("device_token") or "").strip()
    token = header or query
    if header and query and header != query:
        raise AuthError(401, "send one credential")
    if not token:
        logger.info("voice ws denied reason=token_empty")
        raise AuthError(401, "local session required")
    settings = getattr(websocket.app.state, "settings", None) or get_settings()
    from app.core.cloud_super_ai import relays_super_ai

    if relays_super_ai(settings):
        logger.info("voice ws relay to cloud token=set")
        from app.core.access import Principal

        return Principal(kind="device", node_id="cloud-relay", role="conversation")
    principal = await resolve_token("", token)
    if principal.kind != "device":
        logger.info("voice ws denied reason=kind kind=%s", principal.kind)
        raise AuthError(403, "credential cannot call this endpoint")
    logger.info("voice ws auth device=%s token=set", principal.node_id)
    return principal


def _pending(raw) -> SuperAiPending | None:
    if not isinstance(raw, dict):
        return None
    try:
        return SuperAiPending.model_validate(raw)
    except ValidationError:
        logger.info("voice pending ignored")
        return None


async def recognize(url: str, pcm: bytes) -> str:
    """把 16 kHz 单声道 PCM 交给 voice-runtime。失败时返回空字符串。"""
    timeout = httpx.Timeout(60.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            url.rstrip("/") + "/asr",
            content=pcm,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Sample-Rate": str(_SAMPLE_RATE),
                "X-Encoding": "pcm_s16le",
                "X-Channels": "1",
            },
        )
    if response.status_code != 200:
        logger.info("voice asr http=%s", response.status_code)
        return ""
    data = response.json()
    text = str(data.get("text") or "").strip()
    logger.info("voice asr chars=%s mock=%s", len(text), int(bool(data.get("mock"))))
    return text


async def speak(url: str, text: str) -> bytes:
    """把回复交给 voice-runtime，取回 16 kHz PCM。"""
    timeout = httpx.Timeout(90.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            url.rstrip("/") + "/tts",
            json={"text": text, "sample_rate": _SAMPLE_RATE, "format": "pcm_s16le"},
        )
    if response.status_code != 200 or not response.content:
        logger.info("voice tts http=%s bytes=%s", response.status_code, len(response.content))
        return b""
    logger.info("voice tts bytes=%s", len(response.content))
    return response.content


async def _send_tts(websocket: WebSocket, pcm: bytes) -> None:
    await websocket.send_json(
        {
            "type": "ac.tts_start",
            "bytes": len(pcm),
            "sample_rate": _SAMPLE_RATE,
            "encoding": "pcm_s16le",
        }
    )
    for off in range(0, len(pcm), _TTS_CHUNK):
        await websocket.send_bytes(pcm[off : off + _TTS_CHUNK])
    await websocket.send_json({"type": "ac.tts_end"})


async def _audio_for(url: str, reply: str) -> bytes:
    if url and reply.strip():
        try:
            pcm = await speak(url, reply)
        except Exception as exc:
            logger.info("voice tts failed err=%s", type(exc).__name__)
            pcm = b""
        if pcm:
            return pcm
    return tone_pcm()


async def _finish_turn(
    websocket: WebSocket, *, text: str, reply: str, intent: str, result=None, audio: bytes = b""
) -> None:
    await websocket.send_json({"type": "ac.stt", "text": text})
    body = {
        "type": "ac.reply",
        "reply": reply,
        "intent": intent,
        "confirmation_id": "",
        "task_id": "",
    }
    task_id = ""
    if result is not None:
        body["reply"] = result.reply
        body["intent"] = result.intent
        body["confirmation_id"] = result.confirmation_id or ""
        task_id = result.task_id or ""
        body["task_id"] = task_id
        if result.pending is not None:
            body["pending"] = result.pending.model_dump()
    await websocket.send_json(body)
    await _send_tts(websocket, audio or tone_pcm())
    await websocket.send_json({"type": "ac.turn_done", "task_id": task_id})
    logger.info(
        "voice turn device_reply intent=%s task=%s stt_chars=%s",
        body["intent"],
        task_id or "-",
        len(text),
    )


@router.websocket("/ws")
async def voice_socket(websocket: WebSocket) -> None:
    settings = getattr(websocket.app.state, "settings", None) or get_settings()
    try:
        principal = await _device_principal(websocket)
    except AuthError as exc:
        logger.info("voice ws denied status=%s detail=%s", exc.status_code, exc.detail)
        raise WebSocketException(code=1008, reason=exc.detail) from exc

    await websocket.accept()
    logger.info("voice ws open device=%s", principal.node_id)
    workspace = "cyber"
    session_id = principal.node_id
    confirmation_id = ""
    pending = None
    pcm = bytearray()
    heard_hello = False

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            chunk = message.get("bytes")
            if chunk is not None:
                _clip_pcm(pcm, chunk)
                continue
            raw = message.get("text") or ""
            try:
                data = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                logger.info("voice bad json device=%s", principal.node_id)
                await websocket.send_json({"type": "ac.error", "detail": "bad json"})
                continue
            kind = str(data.get("type") or "")
            if kind == "ac.hello":
                workspace = str(data.get("workspace_slug") or "cyber")
                session_id = str(data.get("session_id") or principal.node_id)
                confirmation_id = str(data.get("confirmation_id") or "")
                pending = _pending(data.get("pending"))
                heard_hello = True
                pcm.clear()
                await websocket.send_json(
                    {"type": "ac.hello", "ok": True, "mock": bool(settings.ai_mock_mode)}
                )
                logger.info(
                    "voice hello device=%s mock=%s workspace=%s",
                    principal.node_id,
                    int(bool(settings.ai_mock_mode)),
                    workspace,
                )
                continue
            if kind != "ac.end_utterance":
                continue
            if not heard_hello:
                await websocket.send_json({"type": "ac.error", "detail": "hello required"})
                await websocket.send_json({"type": "ac.turn_done", "task_id": ""})
                pcm.clear()
                continue
            runtime = (settings.voice_runtime_url or "").strip()
            hinted = str(data.get("text") or "").strip()
            captured = bytes(pcm)
            if hinted:
                text = hinted
                source = "hint"
            elif runtime and len(captured) >= 320:
                try:
                    text = await recognize(runtime, captured)
                    source = "asr" if text else "asr_empty"
                except Exception as exc:
                    logger.info("voice asr failed err=%s", type(exc).__name__)
                    text = ""
                    source = "asr_error"
            elif settings.ai_mock_mode and len(captured) >= 320:
                text = "系统是否正常"
                source = "mock"
            else:
                text = ""
                source = "empty"
            logger.info(
                "voice utterance device=%s pcm=%s source=%s",
                principal.node_id,
                len(captured),
                source,
            )
            pcm.clear()
            if not text:
                audio = await _audio_for(runtime, _EMPTY_REPLY)
                await _finish_turn(
                    websocket, text="", reply=_EMPTY_REPLY, intent="empty", audio=audio
                )
                continue
            try:
                result = await device_turn(
                    _token_from(websocket),
                    text,
                    request_id=str(data.get("request_id") or ""),
                    workspace_slug=workspace,
                    pending=pending,
                    registry=websocket.app.state.registry,
                    task_manager=websocket.app.state.task_manager,
                    monitor=websocket.app.state.monitor,
                    channel="voice",
                    confirmation_id=confirmation_id,
                    session_id=session_id,
                )
            except HTTPException as exc:
                await websocket.send_json({"type": "ac.error", "detail": exc.detail})
                await websocket.send_json({"type": "ac.turn_done", "task_id": ""})
                continue
            except DeviceAuthError as exc:
                logger.info("voice turn denied device=%s detail=%s", principal.node_id, exc)
                await websocket.send_json({"type": "ac.error", "detail": str(exc) or "device auth failed"})
                await websocket.send_json({"type": "ac.turn_done", "task_id": ""})
                continue
            pending = result.pending
            confirmation_id = result.confirmation_id or ""
            audio = await _audio_for(runtime, result.reply)
            await _finish_turn(
                websocket,
                text=text,
                reply=result.reply,
                intent=result.intent,
                result=result,
                audio=audio,
            )
    except WebSocketDisconnect:
        logger.info("voice ws disconnect device=%s", principal.node_id)
    except WebSocketException:
        raise
    except Exception:
        logger.exception("voice ws closed device=%s", principal.node_id)


def _token_from(websocket: WebSocket) -> str:
    header = (websocket.headers.get("x-device-token") or "").strip()
    query = (websocket.query_params.get("device_token") or "").strip()
    return header or query
