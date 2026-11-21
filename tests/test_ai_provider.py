"""Provider selection and Codex CLI adapter without network calls."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from samclips import config
from samclips.core import claude, codex
from samclips.services import settings_ui


def test_codex_switch_uses_codex_judge_model(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SAMCLIPS_AI_PROVIDER", "codex")
    monkeypatch.setenv("SAMCLIPS_CODEX_MODEL", "base")
    monkeypatch.setenv("SAMCLIPS_CODEX_JUDGE_MODEL", "judge")
    config.get_settings.cache_clear()
    calls = []
    monkeypatch.setattr(codex, "ask_json", lambda *args, **kw: calls.append(kw) or {"ok": True})
    assert claude.ask_json("task", {"type": "object"}, purpose="test") == {"ok": True}
    assert calls[-1]["model"] == "base"
    assert claude.ask_json("task", {"type": "object"}, purpose="test", model="opus") == {"ok": True}
    assert calls[-1]["model"] == "judge"


def test_provider_is_available_in_settings() -> None:
    item = settings_ui.BY_KEY["ai_provider"]
    assert item.options == ("claude", "codex")
    assert settings_ui.check("ai_provider", "codex") == "codex"


def test_codex_exec_is_isolated_and_reads_schema_output(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(codex.shutil, "which", lambda _binary: "codex")
    monkeypatch.setattr(codex, "_log_call", lambda *_args: None)
    seen = []

    def fake_run(cmd, **kwargs):  # noqa: ANN001
        seen.append((cmd, kwargs))
        assert json.loads(Path(cmd[cmd.index("--output-schema") + 1]).read_text()) == {"type": "object"}
        Path(cmd[cmd.index("--output-last-message") + 1]).write_text('{"answer": 1}')
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(codex.subprocess, "run", fake_run)
    assert codex.ask_json("question", {"type": "object"}, purpose="test") == {"answer": 1}
    cmd, options = seen[0]
    assert "read-only" in cmd and "--ephemeral" in cmd and "--ignore-user-config" in cmd
    assert options["input"].endswith("TASK:\nquestion")


def test_codex_schema_adapts_optional_fields() -> None:
    original = {"type": "object", "properties": {
        "name": {"type": "string"}, "note": {"type": "string"},
    }, "required": ["name"]}
    strict = codex._strict_schema(original)
    assert strict["additionalProperties"] is False
    assert strict["required"] == ["name", "note"]
    assert strict["properties"]["note"]["anyOf"][1] == {"type": "null"}
    assert codex._restore_optional({"name": "x", "note": None}, original) == {"name": "x"}


def test_codex_limit_uses_queue_retry_exception(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(codex.shutil, "which", lambda _binary: "codex")
    monkeypatch.setattr(codex, "_log_call", lambda *_args: None)
    monkeypatch.setattr(codex.subprocess, "run", lambda *_args, **_kw: SimpleNamespace(
        returncode=1, stderr="usage limit reached", stdout=""
    ))
    with pytest.raises(claude.ClaudeLimitError):
        codex.ask_json("question", {"type": "object"}, purpose="test")
