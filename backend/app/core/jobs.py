"""Minimal in-memory background job runner.

Used to run slow, synchronous work (e.g. a large-universe daily-rebalance backtest) off the
request thread so a client can poll for progress instead of holding one HTTP request open for
however long the run takes. Single-process, in-memory only -- fine for this app's one-user/
one-process dev deployment; would need a real queue (Celery/RQ/etc.) behind multiple workers.

`_JOB_MAX_RUNTIME_SECONDS`: a polling client is told a job has "timed out" (status -> "error")
if it's been running longer than this, even though the underlying daemon thread is NOT actually
killed -- Python has no clean way to forcibly stop a running thread. This is a real, meaningful
improvement over the status quo (a client that would otherwise poll forever with no feedback at
all if a single strategy call hangs -- e.g. an actual infinite loop inside one `on_rebalance`
call, which `BacktestEngine.run`'s own `max_execution_seconds` loop-level deadline can't catch
either, since that call never returns control to check it), but it is NOT a hard kill: the
runaway thread keeps consuming CPU in the background until it finishes on its own or the process
restarts. Full isolation would need subprocess-based execution with an OS-level kill signal, a
bigger architectural change -- see docs/ARCHITECTURE.md's trust model section."""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.safe_errors import sanitize_error_message
from app.core.telemetry import ResourceMonitor

_JOB_TTL_SECONDS = 30 * 60
_JOB_MAX_RUNTIME_SECONDS = 15 * 60

# Cap on how many background jobs actually *execute* at once. The heavy compute these run
# (backtests, optimizers, walk-forward) is CPU-bound Python that contends for the GIL, so
# running N of them concurrently doesn't parallelize -- it just makes every one slower and
# hammers the machine. A bounded semaphore keeps at most this many worker threads executing;
# any additional `run_in_background` calls block on the semaphore (cheap: a blocked thread
# holds no CPU) and start as a slot frees, so callers always get their job_id immediately
# and the job simply stays "running" until it's its turn. Env-overridable for operators who
# want more (or fewer) parallel runs.
MAX_CONCURRENT_JOBS = int(os.environ.get("HEIMDALL_MAX_CONCURRENT_JOBS", "2"))
_execution_slots = threading.BoundedSemaphore(MAX_CONCURRENT_JOBS)


@dataclass
class Job:
    id: str
    status: str = "running"  # running | done | error
    completed: int = 0
    total: int = 0
    result: Any = None
    error: str | None = None
    created_at: float = 0.0
    # Set when `get_job` marks an over-running job as errored. The worker thread checks this
    # before writing its final state, so a client can never observe "error" then "done" for
    # the same job (see `get_job`'s timeout branch).
    timed_out: bool = False
    # Runtime resource telemetry for this job (wall/CPU/peak RSS + slowest stages).
    diagnostics: dict[str, Any] | None = None
    # Human-readable current stage reported by the job's progress callback.
    phase: str = ""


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
        job = _jobs.get(job_id)
        if (
            job is not None
            and job.status == "running"
            and time.time() - job.created_at > _JOB_MAX_RUNTIME_SECONDS
        ):
            job.status = "error"
            job.timed_out = True
            job.error = (
                f"Job exceeded the {_JOB_MAX_RUNTIME_SECONDS // 60:.0f}-minute execution limit "
                f"and was marked failed -- this does not stop whatever is still running in the "
                f"background (see this module's docstring), but no further progress will be "
                f"reported for it."
            )
        return job


def run_in_background(job: Job, fn: Callable[[Callable[[int, int], None]], Any]) -> None:
    """Runs `fn(progress_cb)` on a daemon thread, updating `job` in place as it goes."""

    def progress_cb(completed: int, total: int, phase: str | None = None) -> None:
        with _lock:
            job.completed = completed
            job.total = total
            if phase is not None:
                job.phase = phase

    def target() -> None:
        # Block until a compute slot frees up (see MAX_CONCURRENT_JOBS) -- the daemon thread
        # itself is cheap to park, so an overload of submissions just queues in order instead
        # of running everything at once and thrashing the GIL.
        with _execution_slots:
            monitor = ResourceMonitor("job")
            try:
                result = fn(progress_cb)
            except Exception as exc:  # noqa: BLE001 - surfaced to the polling client, not raised here
                snap = monitor.snapshot()
                with _lock:
                    job.diagnostics = snap
                    if job.timed_out:
                        return  # timeout verdict already recorded -- don't overwrite it
                    job.error = sanitize_error_message(str(exc))
                    job.status = "error"
                return
            snap = monitor.snapshot()
            with _lock:
                job.diagnostics = snap
                if job.timed_out:
                    return  # job was marked timed-out while the work was finishing -- keep that verdict
                job.result = result
                job.status = "done"

    threading.Thread(target=target, daemon=True).start()
