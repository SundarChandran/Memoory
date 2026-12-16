"""Today's date in the users' time zone.

Servers run in UTC, but "today" for an Indian user changes at midnight IST,
5.5 hours before UTC. All date rules (expiry, status, notifications) use this.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import settings


def today() -> date:
    """Today's date in settings.timezone (default Asia/Kolkata)."""
    return datetime.now(ZoneInfo(settings.timezone)).date()
