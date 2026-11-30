"""In-memory registry of running / waiting downloads (for the admin queue view)."""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

_ids = itertools.count(1)


class Cancelled(Exception):
    """Raised inside the yt-dlp progress hook to abort a cancelled download."""


@dataclass
class Job:
    user_id: int
    platform: str
    mode: str
    id: int = field(default_factory=lambda: next(_ids))
    state: str = "waiting"          # waiting | running
    created: float = field(default_factory=time.time)
    started: float = 0.0
    cancelled: bool = False


class Registry:
    def __init__(self) -> None:
        self.jobs: dict[int, Job] = {}

    def add(self, job: Job) -> Job:
        self.jobs[job.id] = job
        return job

    def remove(self, job: Job) -> None:
        self.jobs.pop(job.id, None)

    def running(self) -> list[Job]:
        return [j for j in self.jobs.values() if j.state == "running"]

    def waiting(self) -> list[Job]:
        return [j for j in self.jobs.values() if j.state == "waiting"]

    def cancel(self, job_id: int) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False
        job.cancelled = True
        return True
