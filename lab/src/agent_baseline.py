from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import estimate_tokens, extract_profile_updates
from model_provider import build_chat_model


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


_QUESTION_RE = re.compile(
    r"(\?|\b(?:gì|ở\s+đâu|nhắc\s+lại|có\s+biết|không\b.*\?)\b)",
    re.IGNORECASE,
)


class BaselineAgent:
    """Agent A: within-session memory only, no persistent `User.md` or compaction."""

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Return the agent response and update per-thread token accounting."""

        _ = user_id  # Baseline intentionally does not persist or share facts across threads by user_id.
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        session = self.sessions.get(thread_id)
        return session.token_usage if session else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session else 0

    def compaction_count(self, thread_id: str) -> int:
        return 0

    def memory_file_size(self, user_id: str) -> int:
        return 0

    def _collect_thread_facts(self, messages: list[dict[str, str]]) -> dict[str, str]:
        facts: dict[str, str] = {}
        for msg in messages:
            if msg.get("role") == "user":
                facts.update(extract_profile_updates(msg.get("content", "")))
        return facts

    def _generate_offline_text(self, session: SessionState, message: str) -> str:
        prior_messages = session.messages[:-1]
        facts = self._collect_thread_facts(prior_messages)

        if _QUESTION_RE.search(message):
            if not facts:
                return "Mình chưa có thông tin đó trong phiên hội thoại này."
            summary_parts = [f"{k}: {v}" for k, v in facts.items()]
            return "Trong phiên này mình nhớ: " + "; ".join(summary_parts) + "."

        return "Mình đã ghi nhận trong phiên hiện tại."

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})

        turn_prompt_tokens = sum(estimate_tokens(m["content"]) for m in session.messages)
        session.prompt_tokens_processed += turn_prompt_tokens

        response_text = self._generate_offline_text(session, message)
        session.messages.append({"role": "assistant", "content": response_text})
        session.token_usage += estimate_tokens(message) + estimate_tokens(response_text)

        return {
            "response": response_text,
            "prompt_tokens": turn_prompt_tokens,
            "mode": "offline",
        }

    def _maybe_build_langchain_agent(self):
        """Optional live mode builder (unused in offline core)."""

        return build_chat_model(self.config.model)
