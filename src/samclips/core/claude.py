"""
core/claude.py — call Claude Code in headless mode (`claude -p`) like a function.

How it works:
    * the prompt is piped through stdin (avoids Windows' command-line length limit)
    * `--tools ""` turns off all tools → Claude only thinks and answers, it can't touch files
    * `--json-schema` forces the answer into the exact JSON shape we ask for
    * `--output-format json` gives us metadata (cost, errors) + `structured_output`

It runs on the user's Claude subscription — no API key needed.
"""

import json
import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.models import ClaudeCall

log = logging.getLogger(__name__)


class ClaudeError(RuntimeError):
    """Claude call failed (bad output, crash, timeout)."""


class ClaudeLimitError(ClaudeError):
    """Usage limit reached — the job queue should wait and retry later, not give up."""


# Words in Claude's error output that mean "you hit your plan limit"
_LIMIT_HINTS = ("usage limit", "rate limit", "limit reached", "quota", "429", "overloaded")


def _resolve_claude_bin() -> str:
    """Find the full path of the `claude` executable (handles claude.cmd on Windows)."""
    configured = get_settings().claude_bin
    found = shutil.which(configured)
    if not found:
        raise ClaudeError(f"Claude CLI '{configured}' not found on PATH")
    return found


def ask_json(
    prompt: str,
    schema: dict[str, Any],
    *,
    purpose: str,
    system_prompt: str | None = None,
    model: str | None = None,
    images: list[Path] | None = None,
) -> dict[str, Any]:
    """
    Ask Claude a question and get back a dict matching `schema`.

    Args:
        prompt:        the full question (can be long, e.g. a transcript)
        schema:        JSON Schema the answer must follow
        purpose:       short label stored in the usage log ("find_moments", ...)
        system_prompt: optional role/instructions for Claude
        model:         override the model from settings (e.g. "opus")
        images:        image files Claude should look at (it gets read-only access to just
                       those folders via its Read tool; nothing else on disk)

    Raises:
        ClaudeLimitError when the plan limit is hit, ClaudeError for anything else.
    """
    settings = get_settings()
    model = model or settings.claude_model

    # --- Build the command line ---
    cmd = [
        _resolve_claude_bin(),
        "-p",
        "--output-format",
        "json",
        "--no-session-persistence",  # don't clutter session history with automated calls
        "--model",
        model,
        "--json-schema",
        json.dumps(schema),
    ]
    if images:
        # Images: allow ONLY the Read tool, only inside the folders that hold the images
        cmd += ["--tools", "Read", "--allowedTools", "Read"]
        for folder in sorted({str(Path(p).resolve().parent) for p in images}):
            cmd += ["--add-dir", folder]
        listing = "\n".join(f"- {Path(p).resolve()}" for p in images)
        prompt = f"Look at these image files with the Read tool first:\n{listing}\n\n{prompt}"
    else:
        cmd += ["--tools", ""]  # no tools: pure reasoning, nothing on disk can be read or changed
    if system_prompt:
        cmd += ["--system-prompt", system_prompt]

    # --- Run Claude, piping the prompt through stdin ---
    started = time.monotonic()
    error: str | None = None
    cost = 0.0
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=settings.claude_timeout_sec,
        )
        raw_out = (proc.stdout or "").strip()
        raw_err = (proc.stderr or "").strip()

        # --- Detect plan-limit problems first (so the job can be retried later) ---
        combined = f"{raw_out}\n{raw_err}".lower()
        if proc.returncode != 0 and any(h in combined for h in _LIMIT_HINTS):
            raise ClaudeLimitError(raw_err or raw_out or "Claude usage limit reached")
        if proc.returncode != 0:
            raise ClaudeError(f"claude exited {proc.returncode}: {raw_err or raw_out}"[:2000])

        # --- Parse the JSON envelope Claude prints ---
        try:
            envelope = json.loads(raw_out)
        except json.JSONDecodeError as exc:
            raise ClaudeError(f"Claude returned non-JSON output: {raw_out[:500]}") from exc

        cost = float(envelope.get("total_cost_usd") or 0.0)

        # --- An error reported inside the envelope ---
        if envelope.get("is_error"):
            msg = str(envelope.get("result") or envelope)
            if any(h in msg.lower() for h in _LIMIT_HINTS):
                raise ClaudeLimitError(msg)
            raise ClaudeError(msg[:2000])

        # --- Prefer the schema-validated object; fall back to parsing the text result ---
        data = envelope.get("structured_output")
        if data is None:
            data = json.loads(envelope.get("result") or "{}")
        if not isinstance(data, dict):
            raise ClaudeError(f"Unexpected Claude output type: {type(data).__name__}")
        return data

    except subprocess.TimeoutExpired as exc:
        error = f"timeout after {settings.claude_timeout_sec}s"
        raise ClaudeError(error) from exc
    except ClaudeError as exc:
        error = str(exc)
        raise
    finally:
        # --- Always log the call (success or failure) for the usage dashboard ---
        _log_call(purpose, model, error is None, time.monotonic() - started, len(prompt), cost, error)


def _log_call(
    purpose: str, model: str, ok: bool, duration: float, input_chars: int, cost: float, error: str | None
) -> None:
    """Store one row in the claude_calls table; never let logging break the main flow."""
    try:
        with session_scope() as s:
            s.add(
                ClaudeCall(
                    purpose=purpose,
                    model=model,
                    ok=ok,
                    duration_sec=round(duration, 2),
                    input_chars=input_chars,
                    cost_usd=cost,
                    error=(error or None) and error[:2000],
                )
            )
        log.info("claude[%s] %s in %.1fs (%d chars in)", purpose, "ok" if ok else "FAILED", duration, input_chars)
    except Exception:  # pragma: no cover - logging must never crash the pipeline
        log.exception("Could not log Claude call")
