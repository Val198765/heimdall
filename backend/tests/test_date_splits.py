"""Project date-split framework: train / validation / one-time OOS windows."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.date_splits import DateSplits, default_date_splits, validate_stage_window


def test_default_date_splits_are_chronological_and_cover_sample():
    splits = default_date_splits("2025-01-01", "2025-12-31")
    assert splits.train.start == "2025-01-01"
    assert splits.oos.end == "2025-12-31"
    assert splits.train.end < splits.validation.start
    assert splits.validation.end < splits.oos.start
    # Roughly 60/20/20 by inclusive calendar days.
    total = (date(2025, 12, 31) - date(2025, 1, 1)).days + 1
    train = (date.fromisoformat(splits.train.end) - date.fromisoformat(splits.train.start)).days + 1
    val = (date.fromisoformat(splits.validation.end) - date.fromisoformat(splits.validation.start)).days + 1
    oos = (date.fromisoformat(splits.oos.end) - date.fromisoformat(splits.oos.start)).days + 1
    assert train + val + oos == total
    assert abs(train / total - 0.6) < 0.05
    assert abs(val / total - 0.2) < 0.05
    assert abs(oos / total - 0.2) < 0.05


def test_default_date_splits_handles_short_sample_and_rejects_tiny_range():
    tiny = default_date_splits("2025-01-01", "2025-01-03")
    assert tiny.train.start == "2025-01-01"
    assert tiny.oos.end == "2025-01-03"
    assert tiny.train.end < tiny.validation.start
    assert tiny.validation.end < tiny.oos.start
    with pytest.raises(ValueError):
        default_date_splits("2025-01-01", "2025-01-02")
    with pytest.raises(ValueError):
        default_date_splits("2025-02-01", "2025-01-01")


def test_date_splits_reject_overlap_gaps_or_bad_date_order():
    with pytest.raises(ValueError, match="Training must end before Validation"):
        DateSplits(
            train={"start": "2025-01-01", "end": "2025-06-01"},
            validation={"start": "2025-05-01", "end": "2025-08-01"},
            oos={"start": "2025-09-01", "end": "2025-12-01"},
        )
    with pytest.raises(ValueError, match="Validation must end before"):
        DateSplits(
            train={"start": "2025-01-01", "end": "2025-03-01"},
            validation={"start": "2025-03-02", "end": "2025-09-01"},
            oos={"start": "2025-08-01", "end": "2025-12-01"},
        )
    # Gaps between phases are rejected too: Validation/OOS must start the day after the prior phase.
    with pytest.raises(ValueError, match="contiguous: Validation must start the day after"):
        DateSplits(
            train={"start": "2025-01-01", "end": "2025-03-01"},
            validation={"start": "2025-03-03", "end": "2025-06-01"},
            oos={"start": "2025-06-02", "end": "2025-12-01"},
        )
    with pytest.raises(ValueError, match="contiguous: OOS must start the day after"):
        DateSplits(
            train={"start": "2025-01-01", "end": "2025-03-01"},
            validation={"start": "2025-03-02", "end": "2025-06-01"},
            oos={"start": "2025-06-03", "end": "2025-12-01"},
        )
    # Contiguous splits pass.
    ok = DateSplits(
        train={"start": "2025-01-01", "end": "2025-03-01"},
        validation={"start": "2025-03-02", "end": "2025-06-01"},
        oos={"start": "2025-06-02", "end": "2025-12-01"},
    )
    assert ok.train.end == "2025-03-01" and ok.validation.start == "2025-03-02"
    assert ok.validation.end == "2025-06-01" and ok.oos.start == "2025-06-02"


def test_validate_stage_window_requires_exact_configured_dates():
    splits = default_date_splits("2025-01-01", "2025-12-31")
    train = splits.train
    assert validate_stage_window(splits, "train", train.start, train.end) is None
    err = validate_stage_window(splits, "train", "2025-01-01", "2025-12-31")
    assert err and "do not match project train window" in err
    err_bad = validate_stage_window(splits, "unknown", "2025-01-01", "2025-12-31")
    assert err_bad
