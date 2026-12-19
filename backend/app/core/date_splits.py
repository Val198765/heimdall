"""Train / validation / out-of-sample date-split framework for research projects.

Every project carries three ordered, non-overlapping date windows:

    train       -> fit / research models and ideas
    validation  -> compare variants and tune hyperparameters
    oos         -> one-time final out-of-sample evaluation (enforced separately by the
                   project OOS lock in project_store / accounting finalization)

The split model is shared by the project API and the research ML helper so notebook/strategy
experiments use the same definitions as the workflow UI.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, field_validator, model_validator

SPLIT_STAGES: tuple[str, ...] = ("train", "validation", "oos")
SplitStage = Literal["train", "validation", "oos"]

DEFAULT_START = "2025-06-02"
DEFAULT_END = "2026-12-15"


def _parse_day(value: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid ISO date {value!r} (expected YYYY-MM-DD)") from exc


class DateRange(BaseModel):
    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _valid_iso(cls, value: str) -> str:
        return _parse_day(value).isoformat()

    @model_validator(mode="after")
    def _ordered(self) -> "DateRange":
        if _parse_day(self.start) > _parse_day(self.end):
            raise ValueError("date range start must not be after end")
        return self

    def as_dict(self) -> dict[str, str]:
        return {"start": self.start, "end": self.end}


class DateSplits(BaseModel):
    train: DateRange
    validation: DateRange
    oos: DateRange

    @model_validator(mode="after")
    def _chronological(self) -> "DateSplits":
        train_end = _parse_day(self.train.end)
        val_start = _parse_day(self.validation.start)
        val_end = _parse_day(self.validation.end)
        oos_start = _parse_day(self.oos.start)
        if not train_end < val_start:
            raise ValueError(
                "Training must end before Validation starts "
                f"({self.train.end} is not before {self.validation.start})."
            )
        if val_start != train_end + timedelta(days=1):
            raise ValueError(
                "Date splits must be contiguous: Validation must start the day after Training ends "
                f"(Training ends {self.train.end}, Validation starts {self.validation.start})."
            )
        if not val_end < oos_start:
            raise ValueError(
                "Validation must end before the OOS test starts "
                f"({self.validation.end} is not before {self.oos.start})."
            )
        if oos_start != val_end + timedelta(days=1):
            raise ValueError(
                "Date splits must be contiguous: OOS must start the day after Validation ends "
                f"(Validation ends {self.validation.end}, OOS starts {self.oos.start})."
            )
        return self

    def window(self, stage: SplitStage) -> DateRange:
        if stage == "train":
            return self.train
        if stage == "validation":
            return self.validation
        if stage == "oos":
            return self.oos
        raise ValueError(f"unknown split stage {stage!r}; expected one of {SPLIT_STAGES}")

    def as_dict(self) -> dict[str, dict[str, str]]:
        return {
            "train": self.train.as_dict(),
            "validation": self.validation.as_dict(),
            "oos": self.oos.as_dict(),
        }


def default_date_splits(
    start: str | date | None = None,
    end: str | date | None = None,
    ratios: tuple[float, float, float] = (0.6, 0.2, 0.2),
) -> DateSplits:
    """Chronologically split [start, end] into Train / Validation / OOS windows.

    Ratios are by inclusive calendar days, approximated to whole days.  A minimum of three
    days is required so each window has at least one day.
    """
    start_d = _parse_day(start) if start else _parse_day(DEFAULT_START)
    end_d = _parse_day(end) if end else _parse_day(DEFAULT_END)
    if end_d <= start_d:
        raise ValueError("sample end must be after sample start")
    total_days = (end_d - start_d).days + 1
    if total_days < 3:
        raise ValueError("sample period must cover at least 3 calendar days for splits")
    if len(ratios) != 3 or ratios[0] <= 0 or ratios[1] <= 0 or ratios[2] <= 0:
        raise ValueError("ratios must be three positive numbers")
    ratio_sum = float(sum(ratios))
    w_train, w_val, _w_oos = (float(r) / ratio_sum for r in ratios)

    train_days = max(1, int(round(total_days * w_train)))
    val_days = max(1, int(round(total_days * w_val)))
    # Guarantee at least one day for every stage even for very short samples.
    if train_days + val_days >= total_days:
        train_days = max(1, total_days // 3)
        val_days = max(1, (total_days - train_days) // 2)
    oos_days = total_days - train_days - val_days
    if oos_days < 1:
        oos_days = 1
        val_days = max(1, total_days - train_days - oos_days)

    train_end = start_d + timedelta(days=train_days - 1)
    val_start = train_end + timedelta(days=1)
    val_end = val_start + timedelta(days=val_days - 1)
    oos_start = val_end + timedelta(days=1)
    return DateSplits(
        train=DateRange(start=start_d.isoformat(), end=train_end.isoformat()),
        validation=DateRange(start=val_start.isoformat(), end=val_end.isoformat()),
        oos=DateRange(start=oos_start.isoformat(), end=end_d.isoformat()),
    )


def validate_stage_window(
    splits: DateSplits | dict[str, Any],
    stage: str,
    start: Any,
    end: Any,
) -> str | None:
    """Return an error string if `start`/`end` do not match the stage's configured window."""
    try:
        stage_key: SplitStage = stage  # type: ignore[assignment]
        model = splits if isinstance(splits, DateSplits) else DateSplits.model_validate(splits)
        window = model.window(stage_key)
    except Exception as exc:  # noqa: BLE001 - report cleanly to API callers
        return str(exc)
    try:
        req_start = date.fromisoformat(str(start)).isoformat()
        req_end = date.fromisoformat(str(end)).isoformat()
    except (TypeError, ValueError):
        return "request dates must be ISO dates to validate against project splits"
    if req_start != window.start or req_end != window.end:
        return (
            f"Requested dates {req_start}..{req_end} do not match project {stage} window "
            f"{window.start}..{window.end}."
        )
    return None
