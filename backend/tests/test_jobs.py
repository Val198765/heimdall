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
