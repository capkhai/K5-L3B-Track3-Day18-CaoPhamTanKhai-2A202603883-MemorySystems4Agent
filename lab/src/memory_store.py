from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

_SAFE_USER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_QUESTION_HINTS_RE = re.compile(
    r"(\?$|^(?:bạn\s+)?(?:có\s+biết|nhắc\s+lại|thử\s+nhớ|cho\s+mình\s+hỏi)\b"
    r"|\b(?:phải\s+không|tên\s+gì|ở\s+đâu|làm\s+nghề\s+gì|là\s+gì|như\s+thế\s+nào|đâu\s+mới\s+là)\b)",
    re.IGNORECASE,
)
_NOISE_HINTS_RE = re.compile(
    r"(chỉ\s+là\s+câu\s+đùa|đùa\s+với\s+đồng\s+nghiệp|chỉ\s+là\s+nơi\s+đi\s+họp"
    r"|bay\s+ra\s+họp|không\s+phải\s+nơi\s+ở\s+hiện\s+tại|ví\s+dụ\s+cũ"
    r"|đừng\s+lấy\s+nó\s+làm\s+nơi\s+ở|đừng\s+nói\s+.+?\s+nữa)",
    re.IGNORECASE,
)
_NEGATED_LOC_RE = re.compile(
    r"(không\s+còn\s+ở|không\s+sống\s+ở|từ\s+$|trước\s+đó\s+có\s+nhắc|nhắc\s+lại|ví\s+dụ\s+cũ)",
    re.IGNORECASE,
)
_AFTER_NOISE_LOC_RE = re.compile(
    r"^\s*(?:chỉ\s+là\s+nơi|là\s+nơi\s+(?:mình\s+)?(?:vừa\s+)?(?:bay\s+ra\s+)?họp|như\s+ví\s+dụ\s+cũ)",
    re.IGNORECASE,
)


def estimate_tokens(text: str) -> int:
    """Estimate token count from stripped character length (~4 chars/token)."""

    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, math.ceil(len(cleaned) / 4))


def _sanitize_user_id(user_id: str) -> str:
    """Validate and map user_id to a unique, path-safe directory name."""

    raw = (user_id or "").strip()
    if not raw or raw in {".", ".."} or ".." in raw or any(ch in raw for ch in ("/", "\\", ":", "\x00")):
        raise ValueError(f"Unsafe user_id: {user_id!r}")
    if _SAFE_USER_RE.fullmatch(raw):
        return raw
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._") or "user"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{slug}_{digest}"


@dataclass
class UserProfileStore:
    """Persistent storage for per-user `User.md` profiles."""

    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        safe_id = _sanitize_user_id(user_id)
        root_resolved = self.root_dir.resolve()
        target = (self.root_dir / safe_id / "User.md").resolve()
        if not target.is_relative_to(root_resolved):
            raise ValueError(f"Resolved path escapes root_dir for user_id: {user_id!r}")
        return target

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        if not search_text:
            return False
        current = self.read_text(user_id)
        if search_text not in current:
            return False
        updated = current.replace(search_text, replacement, 1)
        self.write_text(user_id, updated)
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        if not path.exists():
            return 0
        return path.stat().st_size

    def facts(self, user_id: str) -> dict[str, str]:
        """Parse key-value bullet lines (`- key: value`) from `User.md`."""

        result: dict[str, str] = {}
        for line in self.read_text(user_id).splitlines():
            match = re.match(r"^-\s*([a-zA-Z0-9_]+)\s*:\s*(.+)$", line.strip())
            if match:
                result[match.group(1)] = match.group(2).strip()
        return result

    def upsert_facts(self, user_id: str, updates: dict[str, str]) -> Path | None:
        """Merge extracted facts into structured `User.md` and persist."""

        if not updates:
            return None
        current = self.facts(user_id)
        for key, value in updates.items():
            cleaned = normalize_text(value)
            if not cleaned:
                continue
            if key == "interests" and key in current:
                existing_items = [x.strip() for x in current[key].split(",") if x.strip()]
                for item in [x.strip() for x in cleaned.split(",") if x.strip()]:
                    if item.casefold() not in {e.casefold() for e in existing_items}:
                        existing_items.append(item)
                current[key] = ", ".join(existing_items)
            elif key == "response_style" and key in current:
                existing_items = [x.strip() for x in current[key].split(",") if x.strip()]
                for item in [x.strip() for x in cleaned.split(",") if x.strip()]:
                    if item == "bullet ngắn" and any("3 bullet" in e for e in existing_items):
                        continue
                    if item.casefold() not in {e.casefold() for e in existing_items}:
                        existing_items.append(item)
                current[key] = ", ".join(existing_items)
            else:
                current[key] = cleaned

        lines = ["# User Profile", ""]
        ordered_keys = [k for k in PROFILE_FIELDS if k in current] + [
            k for k in current if k not in PROFILE_FIELDS
        ]
        for key in ordered_keys:
            lines.append(f"- {key}: {current[key]}")
        return self.write_text(user_id, "\n".join(lines) + "\n")


def _clean_captured_phrase(text: str) -> str:
    cleaned = normalize_text(text).strip(" .,;:!?\"'")
    cleaned = re.split(
        r"\s+(?:nhưng|mà|chứ\s+không|còn\s+|hiện\s+ở|để\s+|cho\s+một|cho\s+startup|nữa\s+nhé|không\s+đổi)\b",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return cleaned.strip(" .,;:!?\"'")


def _extract_location(sentence: str) -> str | None:
    if not re.search(r"(ở|sống|chuyển|nơi\s+ở|làm\s+việc\s+ở)", sentence, re.IGNORECASE):
        return None
    locs = find_known_locations(sentence)
    if not locs:
        return None

    valid_locs: list[str] = []
    for loc, pos in locs:
        before_raw = sentence[max(0, pos - 40) : pos]
        before = re.split(r"[,;]", before_raw)[-1]
        after_raw = sentence[pos + len(loc) : pos + len(loc) + 45]
        after = re.split(r"[,;]", after_raw)[0]
        if _NEGATED_LOC_RE.search(before) or _AFTER_NOISE_LOC_RE.search(after):
            continue
        if re.search(r"\btừ\s+$", before, re.IGNORECASE):
            continue
        valid_locs.append(loc)

    return valid_locs[-1] if valid_locs else None


def _extract_profession(sentence: str) -> str | None:
    if re.search(r"chỉ\s+là\s+câu\s+đùa|đùa\s+với\s+đồng\s+nghiệp", sentence, re.IGNORECASE):
        # Still inspect clauses after comma/period in case the true profession is restated.
        clauses = re.split(r"[,.;]", sentence)
        for clause in clauses:
            if re.search(r"đùa", clause, re.IGNORECASE):
                continue
            prof = _extract_profession(clause)
            if prof:
                return prof
        return None

    # Prefer explicit correction/current profession patterns first.
    patterns = [
        r"(?:chuyển\s+sang|nghề\s+(?:nghiệp\s+)?(?:hiện\s+tại\s+)?(?:của\s+mình\s+)?(?:vẫn\s+)?là|công\s+việc\s+mới\s+.*?\blà)\s+([^,.;!?]+)",
        r"\b(?:đang\s+làm|làm\s+nghề)\s+([^,.;!?]+)",
        r"(?:^|[,.;])\s*nghề\s+([^,.;!?]+)",
        r"mình\s+làm\s+([^,.;!?]+?)(?:\s+chứ\s+không\s+còn|\s+cho\s+|[,.;!?]|$)",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, sentence, re.IGNORECASE):
            prefix = sentence[max(0, match.start() - 25) : match.start()]
            if re.search(r"(không\s+còn|đừng\s+nói|từ)\s*$", prefix, re.IGNORECASE):
                continue
            candidate = _clean_captured_phrase(match.group(1))
            if not candidate or re.search(
                r"^(?:ở|từ\s+xa|việc\s+ở|sạch|benchmark|gì|nghiệp|hiện\s+tại|mới|cũ|nào)\b",
                candidate,
                re.IGNORECASE,
            ):
                continue
            if len(candidate) <= 60:
                return candidate
    return None


def _extract_response_style(sentence: str) -> str | None:
    if not re.search(r"(trả\s+lời|style|bullet|ngắn\s+gọn|câu\s+trả\s+lời)", sentence, re.IGNORECASE):
        return None
    if re.search(r"nhắc\s+lại|hỏi\s+lại|kiểm\s+tra\s+xem", sentence, re.IGNORECASE):
        return None

    parts: list[str] = []
    if re.search(r"3\s*bullet", sentence, re.IGNORECASE):
        parts.append("3 bullet ngắn")
    elif re.search(r"bullet", sentence, re.IGNORECASE):
        parts.append("bullet ngắn")
    if re.search(r"ngắn\s+gọn|gọn|ngắn\b", sentence, re.IGNORECASE):
        parts.append("ngắn gọn")
    if re.search(r"ví\s+dụ\s+thực\s+(?:tế|chiến)", sentence, re.IGNORECASE):
        parts.append("có ví dụ thực tế")
    if re.search(r"trade-?off", sentence, re.IGNORECASE):
        parts.append("nhấn vào trade-off")

    return ", ".join(dict.fromkeys(parts)) if parts else None


def extract_profile_updates(message: str) -> dict[str, str]:
    """Extract stable user profile facts from a user message, ignoring questions and noise."""

    updates: dict[str, str] = {}
    for sentence in split_sentences(message):
        if not sentence or _QUESTION_HINTS_RE.search(sentence):
            continue

        # Name (avoid matching pet names like "corgi tên Bơ")
        name_match = re.search(
            r"(?:mình\s+tên\s+là|tên\s+mình\s+là|tên\s+là|(?:^|[,:;])\s*tên)\s+([A-ZÀ-Ỹ][\wÀ-ỹ]*(?:\s+[A-ZÀ-Ỹ][\wÀ-ỹ]*){0,3})",
            sentence,
        )
        if name_match and not re.search(r"(?:tên\s+gì|corgi|chó|mèo|bé\s+|con\s+)", sentence[: name_match.start() + 10], re.IGNORECASE):
            updates["name"] = name_match.group(1).strip(" .,;:!?")

        # Location
        loc = _extract_location(sentence)
        if loc:
            updates["location"] = loc

        # Profession
        prof = _extract_profession(sentence)
        if prof:
            updates["profession"] = prof

        # Response style
        style = _extract_response_style(sentence)
        if style:
            updates["response_style"] = style

        # Favorite drink
        drink_match = re.search(
            r"(?:đồ\s+uống\s+yêu\s+thích(?:\s+của\s+mình)?(?:\s+vẫn)?\s+là|vẫn\s+uống)\s+([^,.;!?]+)",
            sentence,
            re.IGNORECASE,
        )
        if drink_match:
            drink = _clean_captured_phrase(drink_match.group(1))
            if drink and "như cũ" not in drink.casefold():
                updates["favorite_drink"] = drink
            elif "như cũ" in drink.casefold():
                cleaned_drink = re.sub(r"\s+như\s+cũ$", "", drink, flags=re.IGNORECASE).strip()
                if cleaned_drink:
                    updates["favorite_drink"] = cleaned_drink

        # Favorite food
        food_match = re.search(
            r"món\s+ăn\s+yêu\s+thích(?:\s+của\s+mình)?(?:\s+vẫn)?\s+là\s+([^,.;!?]+)",
            sentence,
            re.IGNORECASE,
        )
        if food_match:
            food = _clean_captured_phrase(food_match.group(1))
            if food:
                updates["favorite_food"] = food

        # Pet
        pet_match = re.search(
            r"nuôi\s+(?:một\s+)?(?:bé\s+|con\s+)?([^,.;!?]+)",
            sentence,
            re.IGNORECASE,
        )
        if pet_match:
            pet = _clean_captured_phrase(pet_match.group(1))
            if pet and "con gì" not in pet.casefold():
                updates["pet"] = pet

        # Technical interests
        if not _NOISE_HINTS_RE.search(sentence):
            interest_match = re.search(
                r"(?:quan\s+tâm\s+nhiều\s+đến|mình\s+thích)\s+([^.;!?]+)",
                sentence,
                re.IGNORECASE,
            )
            if interest_match:
                raw_interest = interest_match.group(1).strip(" .,;:!?")
                if re.search(r"\b(Python|AI|MLOps|RAG|benchmark|agent)\b", raw_interest, re.IGNORECASE):
                    # Drop food/drink tail if mixed in the same sentence, e.g. "Python, AI ứng dụng và cà phê sữa đá"
                    raw_interest = re.sub(r"\s+và\s+cà\s+phê.*$", "", raw_interest, flags=re.IGNORECASE).strip()
                    raw_interest = re.sub(r"\s+và\s+cách\s+trình\s+bày.*$", "", raw_interest, flags=re.IGNORECASE).strip()
                    if raw_interest:
                        updates["interests"] = raw_interest

    return updates


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Create a concise summary of older messages, preserving extracted facts and key snippets."""

    if not messages or max_items <= 0:
        return ""

    fact_notes: list[str] = []
    snippets: list[str] = []
    seen: set[str] = set()

    for msg in messages:
        role = msg.get("role", "user")
        content = normalize_text(msg.get("content", ""))
        if not content:
            continue

        if role == "user":
            facts = extract_profile_updates(content)
            for key, val in facts.items():
                note = f"{key}: {val}"
                if note.casefold() not in seen:
                    seen.add(note.casefold())
                    fact_notes.append(f"- [fact] {note}")

        first_sentence = split_sentences(content)[0] if split_sentences(content) else content
        short = first_sentence[:110].rstrip() + ("..." if len(first_sentence) > 110 else "")
        line = f"- {role}: {short}"
        if line.casefold() not in seen:
            seen.add(line.casefold())
            snippets.append(line)

    combined = fact_notes + snippets
    return "\n".join(combined[:max_items])


def _merge_summaries(previous: str, incoming: str, max_lines: int = 8) -> str:
    """Merge previous and incoming summaries while keeping pinned `[fact]` lines intact."""

    fact_lines: list[str] = []
    other_lines: list[str] = []
    seen: set[str] = set()

    for block in (previous, incoming):
        for raw_line in (block or "").splitlines():
            line = raw_line.strip()
            if not line or line.casefold() in seen:
                continue
            seen.add(line.casefold())
            if line.startswith("- [fact]"):
                fact_lines.append(line)
            else:
                other_lines.append(line)

    remaining_slots = max(0, max_lines - len(fact_lines))
    kept_others = other_lines[-remaining_slots:] if remaining_slots > 0 else []
    return "\n".join(fact_lines + kept_others)


@dataclass
class CompactMemoryManager:
    """Compact memory manager for long threads: keeps recent messages and summarizes older ones."""

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def _ensure_thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {
                "messages": [],
                "summary": "",
                "compactions": 0,
            }
        return self.state[thread_id]

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self._ensure_thread(thread_id)
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})

        summary: str = thread["summary"]  # type: ignore[assignment]
        total_tokens = estimate_tokens(summary) + sum(estimate_tokens(m["content"]) for m in messages)

        if total_tokens > self.threshold_tokens and len(messages) > self.keep_messages:
            split_idx = len(messages) - max(0, self.keep_messages)
            older = messages[:split_idx]
            recent = messages[split_idx:]
            if older:
                new_summary = summarize_messages(older, max_items=4)
                thread["summary"] = _merge_summaries(summary, new_summary, max_lines=8)
                thread["messages"] = recent
                thread["compactions"] = int(thread["compactions"]) + 1  # type: ignore[arg-type]

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if not thread:
            return {"messages": [], "summary": "", "compactions": 0}
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        return {
            "messages": [dict(m) for m in messages],
            "summary": str(thread["summary"]),
            "compactions": int(thread["compactions"]),  # type: ignore[arg-type]
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        if not thread:
            return 0
        return int(thread["compactions"])  # type: ignore[arg-type]
