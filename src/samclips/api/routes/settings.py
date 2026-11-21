"""
api/routes/settings.py — the dashboard's Settings page (services/settings_ui.py does the work).

    GET  /api/settings              every group with its settings + current values
    PUT  /api/settings/{key}        {"value": …} → checked, saved to .env, used within ~a minute
    POST /api/settings/{key}/reset  back to the default
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from samclips.services import settings_ui

router = APIRouter(prefix="/api")


class ValueIn(BaseModel):
    """Body of PUT /api/settings/{key}."""

    value: Any = None


@router.get("/settings")
def list_settings() -> list[dict]:
    """All editable settings, grouped (secrets only show whether they're set)."""
    return settings_ui.groups_view()


@router.put("/settings/{key}")
def update_setting(key: str, body: ValueIn) -> dict:
    """Save one setting; 400 with a plain-words reason when the value isn't allowed."""
    try:
        settings_ui.set_value(key, body.value)
    except settings_ui.SettingError as exc:
        raise HTTPException(400, str(exc)) from exc
    return settings_ui.item_view(settings_ui.BY_KEY[key])


@router.post("/settings/{key}/reset")
def reset_setting(key: str) -> dict:
    """Back to the default value."""
    try:
        settings_ui.reset(key)
    except settings_ui.SettingError as exc:
        raise HTTPException(400, str(exc)) from exc
    return settings_ui.item_view(settings_ui.BY_KEY[key])
