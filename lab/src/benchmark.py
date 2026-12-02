from __future__ import annotations

import json
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Read JSON conversations from disk."""

    return json.loads(path.read_text(encoding="utf-8"))


def recall_points(answer: str, expected: list[str]) -> float:
    """Return 1.0 if all expected substrings appear, 0.5 if partial, 0.0 if none or empty expected."""

    if not expected:
        return 0.0
    norm_answer = _norm(answer)
    hits = sum(1 for item in expected if _norm(item) in norm_answer)
    if hits == len(expected):
        return 1.0
    if hits > 0:
        return 0.5
    return 0.0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Deterministic 0-5 heuristic quality score for offline responses.

    Formula:
    - 4.0 * recall_points(answer, expected)
    - +0.5 if answer is non-empty and not an explicit unknown/refusal phrase
    - +0.5 if answer length is concise and informative (10..400 chars)
    """

    cleaned = (answer or "").strip()
    if not cleaned:
        return 0.0

    score = recall_points(cleaned, expected) * 4.0
    norm_cleaned = _norm(cleaned)
    if "chưa có thông tin" not in norm_cleaned and "không biết" not in norm_cleaned:
        score += 0.5
    if 10 <= len(cleaned) <= 400:
        score += 0.5
    return round(min(5.0, max(0.0, score)), 2)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Evaluate one agent over conversations using fresh recall threads after each conversation."""

    _ = config
    unique_users = list(dict.fromkeys(str(conv["user_id"]) for conv in conversations))
    initial_sizes = {uid: int(agent.memory_file_size(uid)) for uid in unique_users}

    all_threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for conv_idx, conv in enumerate(conversations):
        user_id = str(conv["user_id"])
        conv_id = str(conv.get("id", f"conv-{conv_idx}"))
        train_thread = f"train::{conv_idx}::{conv_id}"
        all_threads.append(train_thread)

        for turn in conv.get("turns", []):
            agent.reply(user_id, train_thread, str(turn))

        for q_idx, item in enumerate(conv.get("recall_questions", [])):
            recall_thread = f"recall::{conv_idx}::{conv_id}::{q_idx}"
            all_threads.append(recall_thread)
            question = str(item["question"])
            expected = [str(x) for x in item.get("expected_contains", [])]

            result = agent.reply(user_id, recall_thread, question)
            answer = str(result.get("response", ""))

            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    agent_tokens = sum(int(agent.token_usage(tid)) for tid in all_threads)
    prompt_tokens = sum(int(agent.prompt_token_usage(tid)) for tid in all_threads)
    compactions = sum(int(agent.compaction_count(tid)) for tid in all_threads)
    memory_growth = sum(int(agent.memory_file_size(uid)) - initial_sizes[uid] for uid in unique_users)

    avg_recall = round(sum(recall_scores) / len(recall_scores), 4) if recall_scores else 0.0
    avg_quality = round(sum(quality_scores) / len(quality_scores), 2) if quality_scores else 0.0

    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=agent_tokens,
        prompt_tokens_processed=prompt_tokens,
        recall_score=avg_recall,
        response_quality=avg_quality,
        memory_growth_bytes=memory_growth,
        compactions=compactions,
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Format benchmark rows as a Markdown comparison table."""

    header = (
        "| Agent | Agent tokens only | Prompt tokens processed | "
        "Cross-session recall | Response quality | Memory growth (bytes) | Compactions |"
    )
    sep = "|---|---:|---:|---:|---:|---:|---:|"
    lines = [header, sep]
    for row in rows:
        lines.append(
            f"| {row.agent_name} | {row.agent_tokens_only} | {row.prompt_tokens_processed} | "
            f"{row.recall_score:.2f} | {row.response_quality:.2f} | "
            f"{row.memory_growth_bytes} | {row.compactions} |"
        )
    return "\n".join(lines)


def _run_suite(title: str, conversations: list[dict[str, Any]], base_config) -> str:
    rows: list[BenchmarkRow] = []
    for label, agent_cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
        with tempfile.TemporaryDirectory() as tmp_dir:
            suite_config = replace(base_config, state_dir=Path(tmp_dir))
            agent = agent_cls(suite_config, force_offline=True)
            rows.append(run_agent_benchmark(label, agent, conversations, suite_config))
    return f"## {title}\n\n{format_rows(rows)}"


def main() -> None:
    """Run Standard and Long-Context Stress benchmark suites offline."""

    config = load_config(Path(__file__).resolve().parents[2])
    standard = load_conversations(config.data_dir / "conversations.json")
    stress = load_conversations(config.data_dir / "advanced_long_context.json")

    print(_run_suite("Standard Benchmark", standard, config))
    print()
    print(_run_suite("Long-Context Stress Benchmark", stress, config))


if __name__ == "__main__":
    main()
