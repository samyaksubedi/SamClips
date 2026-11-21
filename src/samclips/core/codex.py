"""Codex CLI adapter for the same JSON tasks used by the Claude adapter."""

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from samclips import paths
from samclips.config import get_settings
from samclips.core.claude import ClaudeError, ClaudeLimitError, _log_call

_LIMIT_HINTS = ("usage limit", "rate limit", "limit reached", "quota", "429", "too many requests")


def find_binary() -> str | None:
    """
    The Codex CLI to run: the configured one if it's on PATH, otherwise the CLI bundled with the
    Codex desktop app (%LOCALAPPDATA%/OpenAI/Codex/bin/<version>/codex.exe — newest copy wins,
    because the version folder changes on every app update).
    """
    found = shutil.which(get_settings().codex_bin)
    if found:
        return found
    import os

    bundled = Path(os.environ.get("LOCALAPPDATA", "")) / "OpenAI" / "Codex" / "bin"
    copies = sorted(bundled.glob("*/codex.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    return str(copies[0]) if copies else None


def default_model() -> str | None:
    """
    The `model` from ~/.codex/config.toml. We run Codex with --ignore-user-config (no MCP servers,
    plugins or personal instructions leak in), so the configured model has to be passed explicitly.
    """
    import tomllib

    try:
        with (Path.home() / ".codex" / "config.toml").open("rb") as f:
            model = tomllib.load(f).get("model")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return model if isinstance(model, str) and model else None


def _strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Convert Claude's optional object fields to Codex's required nullable fields."""
    out = {key: value for key, value in schema.items() if key not in ("properties", "items", "anyOf", "oneOf")}
    if "properties" in schema:
        required = set(schema.get("required", []))
        out["properties"] = {}
        for key, value in schema["properties"].items():
            prop = _strict_schema(value)
            if key not in required and "null" not in (prop.get("type") if isinstance(prop.get("type"), list) else []):
                prop = {"anyOf": [prop, {"type": "null"}]}
            out["properties"][key] = prop
        out["required"] = list(schema["properties"])
        out["additionalProperties"] = False
    if "items" in schema:
        out["items"] = _strict_schema(schema["items"])
    for union in ("anyOf", "oneOf"):
        if union in schema:
            out[union] = [_strict_schema(part) for part in schema[union]]
    return out


def _restore_optional(data: Any, schema: dict[str, Any]) -> Any:
    """Remove nulls added solely to satisfy the strict schema."""
    if isinstance(data, list) and "items" in schema:
        return [_restore_optional(item, schema["items"]) for item in data]
    if not isinstance(data, dict) or "properties" not in schema:
        return data
    required = set(schema.get("required", []))
    return {
        key: _restore_optional(value, schema["properties"][key])
        for key, value in data.items()
        if key in schema["properties"] and (value is not None or key in required)
    }


def ask_json(
    prompt: str,
    schema: dict[str, Any],
    *,
    purpose: str,
    system_prompt: str | None = None,
    model: str | None = None,
    images: list[Path] | None = None,
) -> dict[str, Any]:
    """Run an isolated, read-only Codex task and return its schema-shaped JSON answer."""
    settings = get_settings()
    binary = find_binary()
    if not binary:
        raise ClaudeError(f"Codex CLI '{settings.codex_bin}' not found (PATH or the Codex app)")
    paths.tmp_dir().mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    error: str | None = None
    # Model: caller's choice → settings → ~/.codex/config.toml → the CLI's built-in default
    model = model or settings.codex_model or default_model()
    chosen_model = model or "default"
    try:
        with tempfile.TemporaryDirectory(prefix="codex_ai_", dir=paths.tmp_dir()) as folder:
            workdir = Path(folder)
            schema_file = workdir / "schema.json"
            answer_file = workdir / "answer.json"
            schema_file.write_text(json.dumps(_strict_schema(schema)), encoding="utf-8")
            cmd = [
                binary, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                "--sandbox", "read-only", "--cd", str(workdir),
                "--output-schema", str(schema_file), "--output-last-message", str(answer_file),
            ]
            if model:
                cmd += ["--model", model]
            for image in images or []:
                cmd += ["--image", str(Path(image).resolve())]
            instructions = (
                "Answer the supplied task using only the text and attached images. "
                "Do not use tools or read other files. Return only the requested JSON object."
            )
            if system_prompt:
                instructions += f"\n\nSYSTEM CONTEXT:\n{system_prompt}"
            proc = subprocess.run(
                cmd + ["-"], input=f"{instructions}\n\nTASK:\n{prompt}", cwd=workdir,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=settings.codex_timeout_sec,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "Codex failed").strip()[-2000:]
                if any(hint in detail.lower() for hint in _LIMIT_HINTS):
                    raise ClaudeLimitError(detail)
                raise ClaudeError(f"codex exited {proc.returncode}: {detail}")
            if not answer_file.exists():
                raise ClaudeError("Codex returned no final answer")
            try:
                result = json.loads(answer_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ClaudeError("Codex returned invalid JSON") from exc
            if not isinstance(result, dict):
                raise ClaudeError(f"Unexpected Codex output type: {type(result).__name__}")
            return _restore_optional(result, schema)
    except subprocess.TimeoutExpired as exc:
        error = f"timeout after {settings.codex_timeout_sec}s"
        raise ClaudeError(error) from exc
    except ClaudeError as exc:
        error = str(exc)
        raise
    finally:
        _log_call(purpose, f"codex:{chosen_model}", error is None, time.monotonic() - started, len(prompt), 0.0, error)
