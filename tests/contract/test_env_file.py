"""本机 `.env` 的读取（角色包 §4：环境变量 → 用户级 .env → 凭据管理器）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from mathagent.ai.client import default_env, load_env_file


def test_reads_keys_and_ignores_comments_and_junk(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# 注释行\n"
        "\n"
        "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE=https://example.invalid\n"
        "MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE = deepseek-flash \n"
        "坏行没有等号\n"
        '带引号的="https://a.invalid"\n',
        encoding="utf-8",
    )
    values = load_env_file(env_file)
    assert values["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"] == "https://example.invalid"
    assert values["MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE"] == "deepseek-flash"
    assert values["带引号的"] == "https://a.invalid"
    assert "坏行没有等号" not in values


def test_missing_file_is_empty_not_an_error(tmp_path: Path) -> None:
    assert load_env_file(tmp_path / "nope.env") == {}


def test_process_env_wins_over_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("ONLY_FILE=1\nBOTH=file\n", encoding="utf-8")
    monkeypatch.setenv("BOTH", "process")
    monkeypatch.delenv("ONLY_FILE", raising=False)

    merged = default_env(tmp_path)

    assert merged["BOTH"] == "process", "环境变量优先级更高"
    assert merged["ONLY_FILE"] == "1", ".env 只补缺的字段"
