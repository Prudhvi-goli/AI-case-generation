"""Application paths, environment defaults, and secret resolution."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
EXPORT_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "app.db"

DEFAULT_MODELS = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-4-carbon",
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "company_name": "Acme Action Studio",
    "environment": "staging",
    "auto_notify": True,
    "alert_threshold": 5000,
    "digest_schedule": "daily_0900",
    "notification_channel": "ops-alerts@example.com",
    "retention_days": 30,
}

load_dotenv(APP_ROOT / ".env", override=False)


def ensure_data_dirs() -> None:
    """Create local data, upload, and export directories if missing."""
    for folder in (DATA_DIR, UPLOAD_DIR, EXPORT_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def safe_path_within(base_dir: Path, target_path: Path) -> Path:
    """Resolve target_path and verify it remains inside base_dir."""
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    if resolved_base != resolved_target and resolved_base not in resolved_target.parents:
        raise ValueError(f"Path escapes allowed directory: {target_path}")
    return resolved_target


def resolve_api_key(session_key: str | None = None) -> str:
    """Resolve the Gemini API key from session input, environment, or Streamlit secrets."""
    if session_key and session_key.strip():
        return session_key.strip()

    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.getenv(env_name, "").strip()
        if val:
            return val

    try:
        import streamlit as st

        for secret_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            val = str(st.secrets.get(secret_name, "")).strip()
            if val:
                return val
    except Exception:
        pass

    return ""


def get_default_model() -> str:
    """Return the configured default Gemini model identifier."""
    return os.getenv("GEMINI_DEFAULT_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
