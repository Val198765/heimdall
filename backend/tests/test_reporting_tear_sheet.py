"""Edge-case coverage for the tear-sheet renderers -- previously only exercised indirectly
through test_api_margin_reports.py's endpoint-level smoke calls, which never hit an empty
return series, all-NaN metrics, or a zero-trade blotter."""

from datetime import date

import pandas as pd

from app.reporting.tear_sheet import TearSheetData, render_excel, render_pdf

PDF_MAGIC = b"%PDF-"
XLSX_MAGIC = b"PK\x03\x04"  # zip local-file-header signature (xlsx is a zip container)


def _base_kwargs(**overrides) -> dict:
    idx = pd.date_range("2024-01-01", periods=5, freq="D")
    returns = pd.Series([0.0] * 5, index=idx)
    kwargs = dict(
        name="Test Report",
        benchmark_label="SPY",
        start=date(2024, 1, 1),
        end=date(2024, 1, 5),
        gross_returns=returns,
        net_returns=returns,
        benchmark_returns=returns,
        gross_metrics={},
        net_metrics={},
        cost_totals=None,
        weights_history=pd.DataFrame({"AAA": [0.5] * 5}, index=idx),
        bars_by_symbol={},
    )
    kwargs.update(overrides)
    return kwargs


def test_render_pdf_and_excel_handle_fully_empty_return_series():
    empty = pd.Series(dtype=float)
    data = TearSheetData(
        **_base_kwargs(
            gross_returns=empty,
            net_returns=empty,
            benchmark_returns=empty,
            weights_history=pd.DataFrame(),
        )
    )
    pdf = render_pdf(data)
    assert pdf.startswith(PDF_MAGIC)

    xlsx = render_excel(data)
    assert xlsx.startswith(XLSX_MAGIC)


def test_render_pdf_and_excel_handle_all_nan_metrics():
    nan_metrics = {
        "sharpe": float("nan"),
        "sortino": None,
        "calmar": float("nan"),
        "max_drawdown": None,
        "max_drawdown_duration_days": None,
        "beta": float("nan"),
        "information_ratio": None,
        "jensens_alpha": float("nan"),
        "m2_alpha": None,
        "treynor_ratio": float("nan"),
    }
    data = TearSheetData(**_base_kwargs(gross_metrics=nan_metrics, net_metrics=nan_metrics))

    pdf = render_pdf(data)
    assert pdf.startswith(PDF_MAGIC)

    xlsx = render_excel(data)
    assert xlsx.startswith(XLSX_MAGIC)


def test_render_pdf_and_excel_handle_zero_trade_blotter():
    """`fills=[]` is today's default for the continuous-weight engine (no whole-share trades to
    log), and `margin_events=[]` is the default outside reg_t mode -- both should render an
    empty-but-valid blotter/margin section rather than erroring on an empty list."""
    data = TearSheetData(**_base_kwargs(fills=[], margin_events=[], realized_gains=[]))

    pdf = render_pdf(data)
    assert pdf.startswith(PDF_MAGIC)

    xlsx = render_excel(data)
    assert xlsx.startswith(XLSX_MAGIC)


def test_render_handles_reg_t_cost_totals_with_zero_violations():
    cost_totals = {
        "total_commission": 0.0,
        "total_slippage": 0.0,
        "total_financing": 0.0,
        "total_mer": 0.0,
        "trading_expense_ratio_annualized": 0.0,
        "financing_expense_ratio_annualized": 0.0,
        "mer_realized_annualized": 0.0,
        "total_expense_ratio_annualized": 0.0,
        "reg_t_initial_violation_days": 0,
        "reg_t_maintenance_call_days": 0,
        "forced_liquidation_days": 0,
    }
    data = TearSheetData(**_base_kwargs(cost_totals=cost_totals))

    pdf = render_pdf(data)
    assert pdf.startswith(PDF_MAGIC)

    xlsx = render_excel(data)
    assert xlsx.startswith(XLSX_MAGIC)
