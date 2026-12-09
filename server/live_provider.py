"""GPT-Live transport. The server owns session configuration and the sideband.

There is deliberately no public endpoint in this module. The session controller
authenticates the caller, reserves budget, and records the provider ID before
releasing the SDP answer. It owns all retry, replay and finalization decisions.
"""

from __future__ import annotations

import ssl
import math
import os
from typing import Any, AsyncIterator, Iterable
from uuid import uuid4

from openai import APIConnectionError, APIError, APIStatusError, AsyncOpenAI
from websockets.exceptions import InvalidStatus

from .core import openai_key

FRONTEND_EVENTS = (
    "session.started",
    "session.input_transcript.delta",
    "session.output_transcript.delta",
    "session.usage.updated",
    "session.paused",
    "session.resumed",
    "session.closed",
    "error",
)
CAPTION_ROLES = {
    "session.input_transcript.delta": "user",
    "session.output_transcript.delta": "assistant",
}
AUDIO_EVENTS = {"session.input_audio.append", "session.output_audio.delta"}


class ProviderError(Exception):
    """Safe-to-display error. Uncertain creations must not be retried blindly."""

    def __init__(
        self,
        status: int,
        message: str,
        uncertain: bool = False,
        provider_id: str | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.uncertain = uncertain
        self.provider_id = provider_id


def _client() -> AsyncOpenAI:
    key = openai_key()
    if not key:
        raise ProviderError(503, "服务器尚未配置 OPENAI_API_KEY。")
    return AsyncOpenAI(
        api_key=key,
        base_url="https://api.openai.com/v1",
        websocket_base_url="wss://api.openai.com/v1",
        max_retries=0,
        timeout=20,
    )


def _api_error(status: int, *, creating: bool) -> ProviderError:
    hints = {
        400: "请核对服务端会话配置、音色及浏览器的 SDP。",
        401: "请检查服务端 OpenAI 项目密钥。",
        403: "请检查项目的 GPT-Live 权限与服务地区。",
        404: "请检查模型权限或语音会话是否已过期。",
        409: "会话状态发生冲突，请检查当前会话。",
        422: "请检查会话配置与 SDP 格式。",
        429: "已触及上游速率或额度限制，请检查项目配额，稍后重试。",
    }
    reason = hints.get(status, "服务暂时无法完成该请求。")
    return ProviderError(
        status,
        f"OpenAI GPT-Live 返回 HTTP {status}。{reason}",
        creating and status >= 500,
    )


def _initial_input(history: Iterable[dict], opening: str | None) -> list[dict]:
    # Only previously received user/assistant text, never suppressed output or
    # previously generated but unheard advice. The caller filters audibility.
    # Bound UTF-8 bytes conservatively below the 8192 rendered-token input limit.
    items = []
    remaining = 5500
    for record in reversed(list(history)[-64:]):
        role = record.get("role")
        value = record.get("text")
        if (
            role not in ("user", "assistant")
            or not isinstance(value, str)
            or not value.strip()
        ):
            continue
        raw = value.encode()
        if len(raw) > remaining:
            value = raw[-remaining:].decode(errors="ignore")
        remaining -= len(value.encode())
        items.append(
            {
                "type": "message",
                "role": role,
                "content": [
                    {
                        "type": "input_text" if role == "user" else "output_text",
                        "text": value,
                    }
                ],
            }
        )
        if remaining < 4:
            break
    items.reverse()
    if opening:
        items.append(
            {
                "type": "message",
                "role": "developer",
                "content": [
                    {
                        "type": "input_text",
                        "text": opening.encode()[:500].decode(errors="ignore"),
                    }
                ],
            }
        )
    return items


async def create(
    offer: str,
    instructions: str,
    voice: str | None = None,
    *,
    history: Iterable[dict] = (),
    opening: str | None = None,
) -> tuple[str, str]:
    """Create exactly one WebRTC session per request. Never auto-retry POST."""
    if (
        not isinstance(offer, str)
        or not offer.startswith("v=0")
        or len(offer.encode()) > 65_536
    ):
        raise ProviderError(400, "无效或过大的 WebRTC SDP offer。")
    session = {
        "model": os.getenv("LIVE_MODEL", "gpt-live-1.1"),
        "audio": {"output": {"voice": voice or os.getenv("LIVE_VOICE", "vesper")}},
        "instructions": instructions,
        "input": _initial_input(history, opening),
        "store": False,
        "delegation": {"type": "client"},
        "client": {
            "data_channel": {
                "allowed_client_events": [],
                "allowed_server_events": [{"type": name} for name in FRONTEND_EVENTS],
            }
        },
    }
    async with _client() as client:
        try:
            result = await client.live.create(
                session=session, transport={"type": "webrtc", "sdp": offer}
            )
        except APIStatusError as exc:
            # OpenAI documents a session-creation HTTP error as a session that
            # did not start. A bare 5xx from an intermediary cannot prove that
            # OpenAI returned a refusal; retain the lease for that case.
            provider_refusal = (
                isinstance(exc.request_id, str)
                and bool(exc.request_id)
                and isinstance(exc.body, dict)
                and isinstance(exc.body.get("type"), str)
            )
            if exc.status_code == 400 and isinstance(exc.body, dict):
                import re
                fields = [exc.body.get(k) for k in ("code", "param")]
                safe = [v for v in fields if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,120}", v)]
                if safe:
                    raise ProviderError(400, "OpenAI 拒绝了语音连接：" + " · ".join(safe)) from None
            raise _api_error(exc.status_code, creating=not provider_refusal) from None
        except APIConnectionError as exc:
            cause = exc
            while cause is not None:
                if isinstance(cause, ssl.SSLCertVerificationError):
                    raise ProviderError(502, "服务器无法验证 OpenAI 的 TLS 证书，语音请求未发出。") from None
                cause = cause.__cause__
            raise ProviderError(
                502, "建立 GPT-Live 会话时连接中断，创建结果待核对。", uncertain=True
            ) from None
        except APIError:
            raise ProviderError(
                502, "无法确认 GPT-Live 创建结果。", uncertain=True
            ) from None
    sid = getattr(getattr(result, "session", None), "id", None)
    answer = getattr(getattr(result, "transport", None), "sdp", None)
    if (
        not isinstance(sid, str)
        or not sid
        or not isinstance(answer, str)
        or not answer.startswith("v=0")
    ):
        raise ProviderError(
            502, "GPT-Live 返回的会话编号或 SDP answer 无效。", True, sid
        )
    return sid, answer


class Sideband:
    def __init__(self, client: AsyncOpenAI, connection: Any):
        self._client = client
        self._connection = connection

    async def __aiter__(self) -> AsyncIterator[dict]:
        async for event in self._connection:
            kind = event.get("type") if isinstance(event, dict) else event.type
            # The trusted sideband also receives raw PCM. Discard it immediately.
            if kind not in AUDIO_EVENTS:
                yield (
                    event
                    if isinstance(event, dict)
                    else event.model_dump(exclude_none=True)
                )

    async def send(self, command: dict) -> None:
        await self._connection.send(command)

    async def close(self) -> None:
        # This disconnects local transports. Only session.closed confirms billing finalization.
        try:
            await self._connection.close()
        finally:
            await self._client.close()


async def attach(provider_id: str) -> Sideband:
    client = _client()
    try:
        connection = await client.live.sideband.connect(
            session_id=provider_id,
            max_retries=0,
            websocket_connection_options={
                "open_timeout": 8,
                "close_timeout": 3,
                "max_size": 2**20,
            },
        ).enter()
    except BaseException as exc:
        # Also release HTTP resources when the supervising task cancels this attempt.
        await client.close()
        if isinstance(exc, InvalidStatus):
            raise _api_error(exc.response.status_code, creating=False) from None
        if isinstance(exc, (OSError, TimeoutError, APIError)):
            raise ProviderError(502, "GPT-Live 服务端监管连接暂不可用。") from None
        raise
    return Sideband(client, connection)


def _append(kind: str, text: str, task_id: str | None) -> dict:
    # One UTF-8 byte is a conservative upper bound of one text token.
    # Keep each complete control message within the documented 500-token limit.
    if not isinstance(text, str) or len(text.encode()) > 500:
        raise ValueError("实时控制消息最多允许 500 个 UTF-8 字节。")
    return {
        "type": kind,
        "event_id": uuid4().hex,
        "delegation_id": task_id,
        "content": text,
    }


def instructions_command(text: str) -> dict:
    return _append("session.instructions.append", text, None)


def commentary_command(text: str, delegation_id: str | None) -> dict:
    return _append("session.commentary.append", text, delegation_id)


def thinking_command(text: str, delegation_id: str | None = None) -> dict:
    return _append("session.thinking.append", text, delegation_id)


def close_command() -> dict:
    return {"type": "session.close", "event_id": uuid4().hex}


def usage_snapshot(event: dict) -> dict | None:
    if event.get("type") not in {"session.usage.updated", "session.closed"}:
        return None
    usage = event.get("usage")
    if not isinstance(usage, dict):
        return None
    seconds = usage.get("seconds")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        return None
    result = {"seconds": float(seconds)}
    for name in ("active_seconds", "paused_seconds"):
        value = usage.get(name)
        result[name] = value if type(value) is int and value >= 0 else None
    return result


def transcript_fragment(event: dict) -> dict | None:
    role = CAPTION_ROLES.get(event.get("type"))
    text, event_id = event.get("delta"), event.get("event_id")
    start, end = event.get("start_ms"), event.get("end_ms")
    if (
        not role
        or not isinstance(text, str)
        or not isinstance(event_id, str)
        or not event_id
    ):
        return None
    if type(start) is not int or type(end) is not int or not 0 <= start <= end:
        return None
    return {
        "event_id": event_id,
        "role": role,
        "text": text,
        "start_ms": start,
        "end_ms": end,
    }


def delegation_id(event: dict) -> str | None:
    task = event.get("delegation")
    if event.get("type") == "session.delegation.created" and isinstance(task, dict):
        if (
            task.get("target") == "client"
            and isinstance(task.get("id"), str)
            and task["id"]
        ):
            return task["id"]
    return None
