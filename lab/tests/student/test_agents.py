from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path):
    """Build an isolated config in `tmp_path` with a low compact threshold for tests."""

    base = load_config()
    return replace(
        base,
        state_dir=tmp_path,
        compact_threshold_tokens=120,
        compact_keep_messages=2,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """Verify `User.md` can be created, updated, isolated per user, and edited once."""

    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("alice") == ""

    written_path = store.write_text("alice", "Nơi ở: Đà Nẵng và Đà Nẵng")
    store.write_text("bob", "Nơi ở: Nha Trang")

    assert written_path == store.path_for("alice")
    assert store.edit_text("alice", "Đà Nẵng", "Huế") is True
    assert store.read_text("alice") == "Nơi ở: Huế và Đà Nẵng"
    assert store.edit_text("alice", "không tồn tại", "Hà Nội") is False
    assert store.read_text("bob") == "Nơi ở: Nha Trang"
    assert store.file_size("alice") == len("Nơi ở: Huế và Đà Nẵng".encode("utf-8"))


def test_compact_trigger(tmp_path: Path) -> None:
    """Verify long threads trigger compaction while keeping recent messages and thread isolation."""

    _ = tmp_path
    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("thread_a", "user", "Mình tên là Minh Quân.")
    for idx in range(8):
        manager.append(
            "thread_a",
            "user",
            f"Tin tức kỹ thuật dài về hệ thống phân tán và benchmark memory số {idx}. " * 6,
        )
    manager.append("thread_a", "user", "tin nhắn gần nhất một")
    manager.append("thread_a", "assistant", "tin nhắn gần nhất hai")

    ctx = manager.context("thread_a")
    assert manager.compaction_count("thread_a") >= 1
    assert ctx["summary"].strip()
    assert "minh quân" in _norm(str(ctx["summary"]))
    assert ctx["messages"] == [
        {"role": "user", "content": "tin nhắn gần nhất một"},
        {"role": "assistant", "content": "tin nhắn gần nhất hai"},
    ]

    manager.append("thread_b", "user", "chỉ một câu ngắn")
    assert manager.compaction_count("thread_b") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """Verify Advanced recalls updated facts across instance restarts while Baseline forgets."""

    cfg = make_config(tmp_path)
    base = BaselineAgent(cfg, force_offline=True)
    adv = AdvancedAgent(cfg, force_offline=True)

    for turn in (
        "Mình tên là Bảo Trâm. Mình ở Đà Nẵng và làm backend engineer.",
        "Mình không còn ở Đà Nẵng, giờ chuyển sang Huế. Công việc mới là MLOps engineer.",
    ):
        base.reply("user_x", "session_1", turn)
        adv.reply("user_x", "session_1", turn)

    base_ans = _norm(base.reply("user_x", "session_2", "Hiện tại mình ở đâu và làm nghề gì?")["response"])
    assert "huế" not in base_ans and "mlops engineer" not in base_ans

    restarted_adv = AdvancedAgent(cfg, force_offline=True)
    adv_ans = _norm(
        restarted_adv.reply("user_x", "session_2", "Hiện tại mình ở đâu và làm nghề gì?")["response"]
    )
    assert "huế" in adv_ans and "mlops engineer" in adv_ans
    assert "đà nẵng" not in adv_ans and "backend engineer" not in adv_ans


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """Compare prompt load of Baseline vs Advanced on a long thread."""

    cfg = make_config(tmp_path)
    base = BaselineAgent(cfg, force_offline=True)
    adv = AdvancedAgent(cfg, force_offline=True)

    for idx in range(20):
        msg = f"Lượt hội thoại dài {idx}: phân tích trade-off giữa recall và prompt token cost. " * 6
        base.reply("reader", "long_thread", msg)
        adv.reply("reader", "long_thread", msg)

    assert adv.compaction_count("long_thread") > 0
    assert 0 < adv.prompt_token_usage("long_thread") < base.prompt_token_usage("long_thread")
