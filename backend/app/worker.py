"""Daily worker: refresh product statuses and create notifications from the rules.

Usage:
    python -m app.worker          # run now, then every day at NOTIFY_HOUR (default 08:00 IST)
    python -m app.worker --once   # run once and exit (for a Kubernetes CronJob later)

Locally it runs as its own Docker Compose service, next to the API.
"""
import argparse
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import clock
from app.config import settings
from app.db import SessionLocal
from app.rules import RunStats, load_rules, run

log = logging.getLogger("memoory.worker")


def run_once() -> RunStats:
    """One full run. The rules file is read each time, so edits apply next run."""
    rules = load_rules()
    with SessionLocal() as db:
        stats = run(db, rules, clock.today())
    log.info("Checked %d products: %d alerts, %d new notifications",
             stats.products, stats.alerts, stats.created)
    return stats


def seconds_until_next_run(now: datetime, hour: int) -> float:
    """Seconds from `now` (time-zone aware) until the next `hour`:00 in the same zone."""
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def main() -> None:
    """Run now, then sleep until the next scheduled hour, forever (or once)."""
    parser = argparse.ArgumentParser(description="Memoory daily worker")
    parser.add_argument("--once", action="store_true", help="run once and exit")
    once = parser.parse_args().once
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    while True:
        try:
            run_once()
        except Exception:  # noqa: BLE001 - log and keep the schedule; next run may succeed
            log.exception("Worker run failed")
            if once:
                raise
        if once:
            return
        wait = seconds_until_next_run(datetime.now(ZoneInfo(settings.timezone)), settings.notify_hour)
        log.info("Next run in %.1f hours", wait / 3600)
        time.sleep(wait)


if __name__ == "__main__":
    main()
