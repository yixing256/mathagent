"""本机 `.env` 的读取（角色包 §4：环境变量 → 用户级 .env → 凭据管理器）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from mathagent.ai.client import default_env, env_file_candidates, load_env_file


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


def test_user_level_env_wins_over_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """打包后 cwd 是安装目录，用户写的是 %APPDATA%\\mathagent\\.env，必须优先读它。"""
    appdata = tmp_path / "AppData" / "Roaming"
    user_file = appdata / "mathagent" / ".env"
    user_file.parent.mkdir(parents=True)
    user_file.write_text("WHO=user\n", encoding="utf-8")

    work = tmp_path / "install"
    work.mkdir()
    (work / ".env").write_text("WHO=cwd\n", encoding="utf-8")

    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.delenv("MATHAGENT_ENV_FILE", raising=False)
    monkeypatch.delenv("WHO", raising=False)

    assert default_env(work)["WHO"] == "user"


def test_explicit_env_file_beats_user_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    appdata = tmp_path / "appdata"
    (appdata / "mathagent").mkdir(parents=True)
    (appdata / "mathagent" / ".env").write_text("WHO=user\n", encoding="utf-8")
    explicit = tmp_path / "mine.env"
    explicit.write_text("WHO=explicit\n", encoding="utf-8")

    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("MATHAGENT_ENV_FILE", str(explicit))
    monkeypatch.delenv("WHO", raising=False)

    assert default_env(tmp_path)["WHO"] == "explicit"


def test_missing_explicit_env_file_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """指定了不存在的路径不该让整个程序起不来，继续往下找。"""
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env").write_text("WHO=cwd\n", encoding="utf-8")

    monkeypatch.setenv("MATHAGENT_ENV_FILE", str(tmp_path / "gone.env"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "no-appdata"))
    monkeypatch.delenv("WHO", raising=False)

    assert default_env(work)["WHO"] == "cwd"


def test_candidates_order_is_fixed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MATHAGENT_ENV_FILE", str(tmp_path / "a.env"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    paths = env_file_candidates(tmp_path / "work")
    assert paths[0] == tmp_path / "a.env"
    assert paths[1] == tmp_path / "appdata" / "mathagent" / ".env"
    assert paths[2] == tmp_path / "work" / ".env"
