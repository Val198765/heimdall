"""Minimal in-memory background job runner.

Used to run slow, synchronous work (e.g. a large-universe daily-rebalance backtest) off the
request thread so a client can poll for progress instead of holding one HTTP request open for
however long the run takes. Single-process, in-memory only -- fine for this app's one-user/
one-process dev deployment; would need a real queue (Celery/RQ/etc.) behind multiple workers.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_JOB_TTL_SECONDS = 30 * 60


@dataclass
class Job:
    id: str
    status: str = "running"  # running | done | error
    completed: int = 0
    total: int = 0
    result: Any = None
    error: str | None = None
    created_at: float = 0.0


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def _purge_stale() -> None:
    cutoff = time.time() - _JOB_TTL_SECONDS
    stale = [job_id for job_id, job in _jobs.items() if job.created_at < cutoff]
    for job_id in stale:
        del _jobs[job_id]


def create_job() -> Job:
    job = Job(id=uuid.uuid4().hex, created_at=time.time())
    with _lock:
        _purge_stale()
        _jobs[job.id] = job
    return job


def get_job(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id)


def run_in_background(job: Job, fn: Callable[[Callable[[int, int], None]], Any]) -> None:
    """Runs `fn(progress_cb)` on a daemon thread, updating `job` in place as it goes."""

    def progress_cb(completed: int, total: int) -> None:
        with _lock:
            job.completed = completed
            job.total = total

    def target() -> None:
        try:
            result = fn(progress_cb)
        except Exception as exc:  # noqa: BLE001 - surfaced to the polling client, not raised here
            with _lock:
                job.error = str(exc)
                job.status = "error"
            return
        with _lock:
            job.result = result
            job.status = "done"

    threading.Thread(target=target, daemon=True).start()
