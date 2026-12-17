import threading
import time

from app.core import jobs


def test_get_job_returns_running_job_unmodified_within_time_limit():
    job = jobs.create_job()
    fetched = jobs.get_job(job.id)
    assert fetched is not None
    assert fetched.status == "running"


def test_get_job_marks_a_stuck_running_job_as_errored_after_the_runtime_limit(monkeypatch):
    monkeypatch.setattr(jobs, "_JOB_MAX_RUNTIME_SECONDS", 0.05)
    job = jobs.create_job()
    time.sleep(0.1)

    fetched = jobs.get_job(job.id)
    assert fetched is not None
    assert fetched.status == "error"
    assert "execution limit" in fetched.error


def test_get_job_does_not_touch_an_already_completed_job(monkeypatch):
    monkeypatch.setattr(jobs, "_JOB_MAX_RUNTIME_SECONDS", 0.05)
    job = jobs.create_job()
    job.status = "done"
    job.result = {"ok": True}
    time.sleep(0.1)

    fetched = jobs.get_job(job.id)
    assert fetched.status == "done"
    assert fetched.result == {"ok": True}


def test_run_in_background_still_completes_normally_for_fast_work():
    job = jobs.create_job()
    jobs.run_in_background(job, lambda progress_cb: "finished")

    for _ in range(50):
        fetched = jobs.get_job(job.id)
        if fetched.status != "running":
            break
        time.sleep(0.02)

    assert fetched.status == "done"
    assert fetched.result == "finished"


def test_timeout_verdict_is_not_overwritten_by_a_late_finishing_worker(monkeypatch):
    # A job marked timed-out by get_job must keep that verdict even if the underlying worker
    # thread later finishes (or errors) -- a client should never observe "error" then "done".
    monkeypatch.setattr(jobs, "_JOB_MAX_RUNTIME_SECONDS", 0.05)
    job = jobs.create_job()

    def slow_work(progress_cb):
        time.sleep(0.25)
        return "finished_anyway"

    jobs.run_in_background(job, slow_work)
    time.sleep(0.1)

    timed_out = jobs.get_job(job.id)
    assert timed_out is not None
    assert timed_out.status == "error"
    assert timed_out.timed_out is True

    time.sleep(0.25)  # let the worker finish after the timeout verdict

    fetched = jobs.get_job(job.id)
    assert fetched is not None
    assert fetched.status == "error"  # not overwritten to "done"
    assert fetched.timed_out is True
    assert fetched.result is None


def test_concurrent_jobs_are_capped_by_the_execution_semaphore(monkeypatch):
    # Submit more jobs than MAX_CONCURRENT_JOBS and verify at most that many are executing at
    # any moment (the rest block on the semaphore until a slot frees) while every job still
    # completes. This is the "N CPU-bound GIL-thrashing threads" fix from AUDIT_PLAN Phase F.
    monkeypatch.setattr(jobs, "_JOB_MAX_RUNTIME_SECONDS", 60)
    monkeypatch.setattr(jobs, "MAX_CONCURRENT_JOBS", 2)
    jobs._execution_slots = threading.BoundedSemaphore(2)

    active = 0
    peak_active = 0
    lock = threading.Lock()
    start = time.perf_counter()

    def work(progress_cb):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return "done"

    job_ids = []
    for _ in range(5):
        job = jobs.create_job()
        job_ids.append(job.id)
        jobs.run_in_background(job, work)

    # Give all five threads time to reach the semaphore.
    time.sleep(0.15)
    # After a tick the first two slots are done (0.05s each); enough time has passed that
    # peak concurrency would have exceeded the cap if the semaphore weren't enforced.
    assert peak_active <= 2, f"peak_active={peak_active} exceeded MAX_CONCURRENT_JOBS=2"

    for job_id in job_ids:
        fetched = jobs.get_job(job_id)
        for _ in range(100):
            if fetched.status != "running":
                break
            time.sleep(0.02)
            fetched = jobs.get_job(job_id)
        assert fetched.status == "done", f"job {job_id} did not complete"

    elapsed = time.perf_counter() - start
    assert elapsed >= 0.1  # serialized, not all five run at once



def test_job_records_resource_diagnostics():
    from app.core.jobs import create_job, get_job, run_in_background
    import time

    job = create_job()
    run_in_background(job, lambda progress: 42)
    for _ in range(100):
        current = get_job(job.id)
        if current and current.status != "running":
            break
        time.sleep(0.01)
    current = get_job(job.id)
    assert current is not None and current.status == "done"
    assert current.result == 42
    assert current.diagnostics is not None
    assert "wall_seconds" in current.diagnostics
    assert "stages" in current.diagnostics


def test_job_records_phase_from_progress_callback():
    from app.core.jobs import create_job, get_job, run_in_background
    import time

    def work(progress):
        progress(1, 4, "Fetching price history")
        progress(4, 4, "Simulating ledger")
        return "done"

    job = create_job()
    run_in_background(job, work)
    for _ in range(100):
        cur = get_job(job.id)
        if cur and cur.status != "running":
            break
        time.sleep(0.01)
    cur = get_job(job.id)
    assert cur is not None and cur.status == "done"
    assert cur.phase == "Simulating ledger"
    assert cur.completed == 4 and cur.total == 4
