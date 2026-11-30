"""Self-ping so a free host that sleeps on idle keeps the bot awake."""

from __future__ import annotations

import logging
import threading
import time
import urllib.request

log = logging.getLogger("keepalive")


def start(public_url: str, interval_sec: int = 600) -> None:
    """Ping {public_url}/health every interval_sec seconds, forever, in a thread."""
    target = public_url.rstrip("/") + "/health"

    def loop() -> None:
        time.sleep(30)
        while True:
            try:
                with urllib.request.urlopen(target, timeout=30) as resp:
                    log.info("keepalive %s -> %s", target, resp.status)
            except Exception as exc:  # never fatal
                log.warning("keepalive failed: %s", exc)
            time.sleep(interval_sec)

    threading.Thread(target=loop, daemon=True).start()
    log.info("keepalive thread started for %s every %ss", target, interval_sec)
