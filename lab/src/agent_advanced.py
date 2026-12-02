from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    CompactMemoryManager,
    PROFILE_FIELDS,
    UserProfileStore,
    estimate_tokens,
    extract_profile_updates,
)
from model_provider import build_chat_model


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


_FIELD_QUERY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"\b(tên|là\s+ai)\b", re.IGNORECASE)),
    ("location", re.compile(r"\b(ở\s+đâu|nơi\s+ở|đang\s+ở|sống\s+ở|còn\s+ở|đang\s+sống|nơi\s+.*\bsống)\b", re.IGNORECASE)),
    ("profession", re.compile(r"\b(nghề|làm\s+gì|công\s+việc)\b", re.IGNORECASE)),
    ("response_style", re.compile(r"\b(style|kiểu\s+trả\s+lời|trả\s+lời\s+như\s+thế\s+nào)\b", re.IGNORECASE)),
    ("interests", re.compile(r"\b(mối\s+quan\s+tâm|quan\s+tâm|thích\s+kỹ\s+thuật)\b", re.IGNORECASE)),
    ("favorite_drink", re.compile(r"\b(đồ\s+uống|uống)\b", re.IGNORECASE)),
    ("favorite_food", re.compile(r"\b(món\s+ăn|ăn)\b", re.IGNORECASE)),
    ("pet", re.compile(r"\b(nuôi\s+con\s+gì|thú\s+cưng|con\s+gì)\b", re.IGNORECASE)),
)
_QUESTION_RE = re.compile(
    r"(\?|\b(?:gì|ở\s+đâu|nhắc\s+lại|có\s+biết|tóm\s+tắt|đâu\s+mới\s+là)\b)",
    re.IGNORECASE,
)


class AdvancedAgent:
    """Agent B: within-session recent memory + persistent `User.md` + compact memory."""

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Route to deterministic offline mode (or optional live mode)."""

        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return self.compact_memory.compaction_count(thread_id)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        updates = extract_profile_updates(message)
        if updates:
            self.profile_store.upsert_facts(user_id, updates)

        self.compact_memory.append(thread_id, "user", message)

        turn_prompt_tokens = self._estimate_prompt_context_tokens(user_id, thread_id)
        self.thread_prompt_tokens[thread_id] = (
            self.thread_prompt_tokens.get(thread_id, 0) + turn_prompt_tokens
        )

        response_text = self._offline_response(user_id, thread_id, message, has_updates=bool(updates))
        self.compact_memory.append(thread_id, "assistant", response_text)

        self.thread_tokens[thread_id] = (
            self.thread_tokens.get(thread_id, 0)
            + estimate_tokens(message)
            + estimate_tokens(response_text)
        )

        return {
            "response": response_text,
            "prompt_tokens": turn_prompt_tokens,
            "mode": "offline",
        }

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        profile_text = self.profile_store.read_text(user_id)
        ctx = self.compact_memory.context(thread_id)
        summary_text = str(ctx.get("summary", ""))
        messages: list[dict[str, str]] = ctx.get("messages", [])  # type: ignore[assignment]
        recent_tokens = sum(estimate_tokens(m.get("content", "")) for m in messages)
        return estimate_tokens(profile_text) + estimate_tokens(summary_text) + recent_tokens

    def _offline_response(
        self,
        user_id: str,
        thread_id: str,
        message: str,
        has_updates: bool = False,
    ) -> str:
        facts = self.profile_store.facts(user_id)
        _ = self.compact_memory.context(thread_id)

        if _QUESTION_RE.search(message):
            if not facts:
                return "Mình chưa có thông tin đó trong hồ sơ."

            requested_fields = [
                field_name
                for field_name, pattern in _FIELD_QUERY_PATTERNS
                if pattern.search(message) and field_name in facts
            ]
            if not requested_fields:
                requested_fields = [k for k in PROFILE_FIELDS if k in facts] or list(facts.keys())

            parts = [f"{PROFILE_FIELDS.get(k, k)}: {facts[k]}" for k in requested_fields]
            return "Theo hồ sơ của bạn: " + "; ".join(parts) + "."

        if has_updates:
            return "Mình đã cập nhật hồ sơ."
        return "Mình đã ghi nhận."

    def _maybe_build_langchain_agent(self):
        """Optional live mode builder (unused in offline core)."""

        return build_chat_model(self.config.model)
