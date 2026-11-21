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
_LIMIT_HINTS = (
    "usage limit", "usage_limit", "rate limit", "rate_limit", "limit reached", "hit your",
    "quota", "429", "overloaded",
)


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

    Which AI answers:
        * provider "codex" → always Codex
        * provider "claude" (default) → Claude, unless its 5-hour / weekly limit was hit recently;
          then Codex answers instead (when `codex_fallback` is on). A limit hit in the middle of a
          job is handled right here: the same question goes straight to Codex, the job never notices.
          Every `claude_retry_min` minutes Claude is tried again, and takes over once it answers.

    Raises:
        ClaudeLimitError when no AI can answer right now (the job waits and retries, no attempt
        used up), ClaudeError for anything else.
    """
    settings = get_settings()
    call = dict(purpose=purpose, system_prompt=system_prompt, model=model, images=images)
    if settings.ai_provider == "codex":
        return _ask_codex(prompt, schema, **call)
    use_backup = settings.codex_fallback

    # --- Claude limited a moment ago → Codex, no point knocking on Claude every call ---
    if use_backup and _claude_limited():
        return _ask_codex_as_backup(prompt, schema, **call)

    # --- Normal path: Claude. A limit here → remember it, answer this same call with Codex ---
    try:
        data = _ask_claude(prompt, schema, **call)
    except ClaudeLimitError as exc:
        _mark_claude_limited(str(exc))
        if not use_backup:
            raise
        log.warning("Claude limit reached (%s) → Codex takes over", str(exc)[:200])
        _notify(_messages().ai_switched_to_codex(_limit_text(str(exc))), key="ai_fallback_on")
        return _ask_codex_as_backup(prompt, schema, **call)
    _clear_claude_limited()  # Claude answered → it's back (no-op when it never left)
    return data


# --- Claude-limit memory: a small file, shared by the worker, the dashboard and the CLI ---


def _limit_file() -> Path:
    """data/claude_limit.json — {"until": unix time to try Claude again, "reason": Claude's message}."""
    from samclips import paths

    return paths.data_dir() / "claude_limit.json"


def _claude_limited() -> bool:
    """True while we're inside the "Claude is limited, use Codex" window."""
    try:
        until = float(json.loads(_limit_file().read_text(encoding="utf-8"))["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return time.time() < until


def _mark_claude_limited(reason: str) -> None:
    """Start (or extend) the Codex window: Claude is tried again after `claude_retry_min` minutes."""
    until = time.time() + max(1, get_settings().claude_retry_min) * 60
    try:
        f = _limit_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"until": until, "reason": reason[:500]}), encoding="utf-8")
    except OSError:
        log.debug("could not save the Claude limit state", exc_info=True)


def _clear_claude_limited() -> None:
    """Claude answered again → back to Claude (tells Telegram once, if we were on Codex)."""
    f = _limit_file()
    if not f.exists():
        return
    f.unlink(missing_ok=True)
    log.info("Claude is answering again → back from Codex")
    _notify(_messages().ai_back_to_claude(), key="ai_fallback_off")


def is_on_backup() -> bool:
    """For status displays: is Codex currently standing in for Claude?"""
    return get_settings().ai_provider == "claude" and get_settings().codex_fallback and _limit_file().exists()


def _limit_text(raw: str) -> str:
    """Claude's own human message ("You've hit your 5-hour limit · resets 3:55am") out of its JSON."""
    try:
        return str(json.loads(raw).get("result") or "")[:200]
    except (ValueError, AttributeError):
        return raw[:200]


# --- Codex calls ---


def _codex_model_for(model: str | None) -> str | None:
    """A Claude model override (= the judge call) → the Codex judge model; else the normal Codex model."""
    settings = get_settings()
    if model:
        return settings.codex_judge_model or settings.codex_model or None
    return settings.codex_model or None


def _ask_codex(prompt: str, schema: dict[str, Any], *, model: str | None = None, **call: Any) -> dict[str, Any]:
    """Codex answers (codex.py), with the model mapped from Claude's names."""
    from samclips.core.codex import ask_json as codex_ask_json

    return codex_ask_json(prompt, schema, model=_codex_model_for(model), **call)


def _ask_codex_as_backup(prompt: str, schema: dict[str, Any], **call: Any) -> dict[str, Any]:
    """
    Codex standing in for a limited Claude. If Codex can't help either (its own limit, or not
    installed) → ClaudeLimitError, so the job pauses and retries later instead of failing.
    """
    try:
        return _ask_codex(prompt, schema, **call)
    except ClaudeLimitError:
        raise  # both limited → the job queue waits (jobs.py sends the "paused" alert)
    except ClaudeError as exc:
        if "not found" in str(exc):
            raise ClaudeLimitError(f"Claude limit reached and Codex is unavailable: {exc}") from exc
        raise  # a real Codex error (bad answer, timeout) → counts as a normal failed attempt


def _messages():  # noqa: ANN202 - lazy import (core must not import services at load time)
    from samclips.services.notify import messages

    return messages


def _notify(text: str, *, key: str) -> None:
    """Best-effort Telegram note (at most once an hour per key); never breaks an AI call."""
    try:
        from samclips.services.notify.telegram import notify

        notify(text, key=key, cooldown_sec=3600)
    except Exception:  # pragma: no cover - alerts are best-effort
        log.debug("alert failed", exc_info=True)


def _ask_claude(
    prompt: str,
    schema: dict[str, Any],
    *,
    purpose: str,
    system_prompt: str | None = None,
    model: str | None = None,
    images: list[Path] | None = None,
) -> dict[str, Any]:
    """One headless `claude -p` call (see the module docstring). ClaudeLimitError on a plan limit."""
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
            # The envelope's own fields ("api_error_status": 429, "usage_limit_reached") count too,
            # not just the human message ("You've hit your 5-hour limit")
            limit_fields = " ".join(str(envelope.get(k)) for k in ("api_error_status", "api_error", "api_error_type"))
            if any(h in f"{msg} {limit_fields}".lower() for h in _LIMIT_HINTS):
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
