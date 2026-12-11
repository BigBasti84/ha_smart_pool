"""Small helpers shared by the controller modules."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any, Optional

from homeassistant.util import dt as dt_util

# One logger for all controller modules (same logger name as before the 1.0.11 split).
LOGGER = logging.getLogger(f"{__package__}.controller")

BAD_STATES = {"unavailable", "unknown", "none", ""}


def to_float(value: Any) -> Optional[float]:
    try:
        if value is None or str(value).strip().lower() in BAD_STATES:
            return None
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
