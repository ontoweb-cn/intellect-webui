"""Ask Hint: one line the user is likely to type next, for the composer.

GET /api/session/ask-hint?session_id=... (wired in api/routes.py) returns
{"hint": ""} when there is nothing to say. The LLM sees only the tail 4
user/assistant messages; empty sessions never reach the LLM. Hints are cached
in-process keyed by session and transcript length (per worker under
INTELLECT_WEBUI_WORKERS — affects hit rate only), and any failure degrades to
an empty hint so the frontend overlay simply never shows.

Design: docs/plans/2026-10-04-webui-turn-navigator.md §6.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from typing import Any, Mapping

logger = logging.getLogger(__name__)

HISTORY_TURNS = 4
HISTORY_SNIPPET_LIMIT = 700
HINT_LIMIT_ZH, HINT_LIMIT_EN = 44, 110
LLM_TIMEOUT_SECONDS = 12
CACHE_TTL_SECONDS = 30 * 60

_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_LOCK = threading.Lock()
_INFLIGHT: set[str] = set()

_FENCES = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_META_ZH = re.compile(r"你可以|建议问|您可以|试试问")
_META_EN = re.compile(r"you could ask|consider asking|try asking", re.IGNORECASE)
_ASSISTANT_ZH = re.compile(r"好的[，,。]|作为AI|作为人工智能|以下是")
_ASSISTANT_EN = re.compile(r"^(sure|here's|here is|as an ai)\b", re.IGNORECASE)


def _content_text(message: Mapping[str, Any] | None) -> str:
    if not isinstance(message, Mapping):
        return ""
    content = message.get("content") or ""
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, Mapping) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
        return "".join(parts).strip()
    return str(content).strip()


def _collect_history(messages: list) -> list[dict[str, str]]:
    turns: list[dict[str, str]] = []
    for message in messages or []:
        if not isinstance(message, Mapping):
            continue
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        text = _content_text(message)
        if not text:
            continue
        turns.append({"role": str(role), "content": text[:HISTORY_SNIPPET_LIMIT]})
    return turns[-HISTORY_TURNS:]


def _wants_chinese() -> bool:
    try:
        from api.config import load_settings

        return str(load_settings().get("language") or "en").lower().startswith("zh")
    except Exception:
        return False


def _build_messages(history: list[dict[str, str]]) -> list[dict[str, str]]:
    zh = _wants_chinese()
    if zh:
        system = (
            "预测用户接下来最可能在聊天框里打出的一句话。写的是用户会说的话，绝不是助手会回的话，"
            "也不能只是描述一个问题（比如\"你可以问问重试上限\"）。必须具体、可直接发送，"
            "不超过 25 个字。只回复这一句话本身，不要引号，不要解释。对话：\n"
        )
        user_label, assistant_label, tail = "用户", "助手", "下一句："
    else:
        system = (
            "Predict the one line the user is most likely to type into the chat box next. "
            "Write what the USER would say, never what the assistant would reply, and never a "
            "meta description of a question (like \"you could ask about retry limits\"). It must "
            "be specific and directly sendable, at most 12 words. Reply with that line only — "
            "no quotes, no explanation. Conversation:\n"
        )
        user_label, assistant_label, tail = "User", "Assistant", "Next line:"
    transcript = "\n".join(
        f"{user_label if t['role'] == 'user' else assistant_label}：{t['content']}"
        if zh else
        f"{user_label if t['role'] == 'user' else assistant_label}: {t['content']}"
        for t in history
    )
    return [
        {"role": "system", "content": system + transcript},
        {"role": "user", "content": tail},
    ]


def sanitize_hint(raw: Any, last_user_text: str = "") -> str:
    """Reject anything that is not a short, sendable, first-person line."""
    if raw is None:
        return ""
    hint = str(raw).strip()
    hint = _FENCES.sub("", hint).strip()
    hint = hint.strip("\"'“”‘’`“ ”*#-• ")
    if not hint or len(hint.split("\n")) > 1:
        return ""
    hint = re.sub(r"\s+", " ", hint)
    zh = _wants_chinese()
    limit = HINT_LIMIT_ZH if zh else HINT_LIMIT_EN
    if len(hint) > limit:
        return ""
    if (_META_ZH.search(hint) or _META_EN.search(hint)):
        return ""
    if (_ASSISTANT_ZH.search(hint) or _ASSISTANT_EN.search(hint)):
        return ""
    if last_user_text:
        low, last_low = hint.lower(), last_user_text.strip().lower()
        if last_low and (last_low in low or low in last_low):
            return ""
    return hint


def _call_llm(messages: list[dict[str, str]]) -> Any:
    from api.llm_bridge import LlmServiceBridge

    bridge = LlmServiceBridge()

    async def _run():
        return await asyncio.wait_for(
            bridge.chat(messages, temperature=0.7, max_tokens=120),
            timeout=LLM_TIMEOUT_SECONDS,
        )

    return asyncio.run(_run())


def get_ask_hint(session_id: str) -> dict[str, Any]:
    """Never raises; empty hint on any failure or when there is nothing to ask."""
    try:
        if not session_id:
            return {"hint": ""}
        from api.models import get_session

        session = get_session(session_id)
        if not session:
            return {"hint": ""}
        messages = getattr(session, "messages", None) or []
        history = _collect_history(messages)
        if not history:
            return {"hint": ""}
        last_user_text = next(
            (t["content"] for t in reversed(history) if t["role"] == "user"), ""
        )
        digest = hashlib.sha1(
            json.dumps(history, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16]
        cache_key = f"{session_id}\0{digest}"
        now = time.time()
        with _CACHE_LOCK:
            hit = _CACHE.get(cache_key)
            if hit and now - hit[0] <= CACHE_TTL_SECONDS:
                return {"hint": hit[1]}
            if cache_key in _INFLIGHT:
                return {"hint": ""}
            _INFLIGHT.add(cache_key)
        try:
            reply = _call_llm(_build_messages(history))
            hint = sanitize_hint(_reply_text(reply), last_user_text)
            if hint:
                with _CACHE_LOCK:
                    # Keep the map bounded.
                    if len(_CACHE) > 512:
                        _CACHE.clear()
                    _CACHE[cache_key] = (time.time(), hint)
            return {"hint": hint}
        finally:
            with _CACHE_LOCK:
                _INFLIGHT.discard(cache_key)
    except Exception as e:
        logger.debug("ask hint failed: %s", e, exc_info=True)
        return {"hint": ""}


def _reply_text(reply: Any) -> str:
    if isinstance(reply, Mapping):
        choices = reply.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], Mapping) else None
            if isinstance(message, Mapping):
                return str(message.get("content") or "")
        return str(reply.get("content") or "")
    return str(reply or "")
