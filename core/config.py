"""
core/config.py
--------------
Configuration management.
Priority: environment variables (.env) → database settings → hard defaults.
"""

import os
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# Load .env from project root
_env_path = Path(__file__).parent.parent / ".env"
try:
    from dotenv import load_dotenv
    if _env_path.exists():
        load_dotenv(_env_path)
        logger.info("Loaded .env from %s", _env_path)
except ImportError:
    pass

# ------------------------------------------------------------------ #
# Key accessors — always use these, never import directly
# ------------------------------------------------------------------ #

_ENV_MAP = {
    "datalastic_api_key":        "DATALASTIC_API_KEY",
    "stormglass_api_key":        "STORMGLASS_API_KEY",
    "detection_speed_threshold": "DETECTION_SPEED_THRESHOLD",
    "detection_radius_nm":       "DETECTION_RADIUS_NM",
    "detection_min_days":        "DETECTION_MIN_DAYS",
    "detection_gap_days":        "DETECTION_GAP_DAYS",
}


def get(key: str) -> str:
    """
    Get a config value. Checks env vars first, then database.
    """
    env_key = _ENV_MAP.get(key)
    if env_key:
        val = os.environ.get(env_key, "").strip()
        if val:
            return val

    # Fall back to database
    from database import get_setting
    return get_setting(key)


def set_db(key: str, value: str) -> None:
    """Persist a setting to the database (used by the settings page)."""
    from database import set_setting
    set_setting(key, value)

    # Also update environment variable for this session
    env_key = _ENV_MAP.get(key)
    if env_key:
        os.environ[env_key] = value


def env_source(key: str) -> str:
    """Return where a key is coming from: 'env', 'database', or 'default'."""
    env_key = _ENV_MAP.get(key)
    if env_key and os.environ.get(env_key, "").strip():
        return "env"
    from database import get_setting
    if get_setting(key):
        return "database"
    return "default"
