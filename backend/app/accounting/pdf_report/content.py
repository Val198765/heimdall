"""Narrative copy and disclosure content for the PDF report engine."""

from __future__ import annotations

from app.accounting.pdf_report.data import ReportData
from app.accounting.pdf_report.formatting import (
    esc,
    fmt_pct,
    fmt_ratio,
    fmt_signed_pct,
    safe_float,
)


def strategy_display_name(data: ReportData) -> str:
    return esc(data.name)


def benchmark_label(data: ReportData) -> str:
    return esc(data.benchmark_label)


def executive_narrative(data: ReportData, *, short: bool = False) -> str:
    name = esc(data.name)
    total = fmt_pct(data.metric("total_return"))
    ann = fmt_pct(data.metric("annualized_return"))
    vol = fmt_pct(data.metric("annualized_vol"))
    sharpe = fmt_ratio(data.metric("sharpe"))
    mdd = fmt_pct(data.metric("max_drawdown"))
    if data.has_benchmark:
        bm_total = fmt_pct(data.bm_metrics.get("total_return"))
        active = fmt_signed_pct(data.comparison.get("active_return_annualized"))
        te = fmt_pct(data.comparison.get("tracking_error"))
        ir = fmt_ratio(data.comparison.get("information_ratio"))
        beta = fmt_ratio(data.comparison.get("beta"))
        alpha = fmt_signed_pct(data.comparison.get("jensens_alpha"))
        text = (
            f"Over {esc(data.period_start)} to {esc(data.period_end)}, <b>{name}</b> returned "
            f"<b>{total}</b> cumulative net ({ann} annualized; volatility {vol}) versus "
            f"<b>{bm_total}</b> for {esc(data.benchmark_short)}. Annualized active return was "
            f"{active}, tracking error {te}, information ratio {ir}, beta {beta} and Jensen's "
            f"alpha {alpha}; maximum drawdown was {mdd}."
        )
    else:
        text = (
            f"Over {esc(data.period_start)} to {esc(data.period_end)}, <b>{name}</b> returned "
            f"<b>{total}</b> cumulative net ({ann} annualized; volatility {vol}), with a Sharpe "
            f"ratio of {sharpe} and maximum drawdown of {mdd}. No point-in-time index benchmark "
            "was attached, so statistics are shown on an absolute basis."
        )
    return text

def performance_commentary(data: ReportData) -> str:
    total = fmt_pct(data.metric("total_return"))
    ann = fmt_pct(data.metric("annualized_return"))
    vol = fmt_pct(data.metric("annualized_vol"))
    sharpe = fmt_ratio(data.metric("sharpe"))
    mdd = fmt_pct(data.metric("max_drawdown"))
    if data.has_benchmark:
        bm_total = fmt_pct(data.bm_metrics.get("total_return"))
        bm_ann = fmt_pct(data.bm_metrics.get("annualized_return"))
        active = fmt_signed_pct(data.comparison.get("active_return_annualized"))
        ir = fmt_ratio(data.comparison.get("information_ratio"))
        beta = fmt_ratio(data.comparison.get("beta"))
        return (
            f"Over the full review period the strategy returned {total} net versus {bm_total} "
            f"for {esc(data.benchmark_short)}, with annualized returns of {ann} and {bm_ann} "
            f"respectively. Annualized volatility was {vol}, beta {beta}, active return {active} "
            f"and information ratio {ir}. The strategy's Sharpe ratio was {sharpe} and maximum "
            f"drawdown {mdd}. Benchmark comparison is index-level; Norgate provides point-in-time "
            "membership but not daily index constituent weights."
        )
    return (
        f"Over the full review period the strategy returned {total} net with annualized return "
        f"{ann}, annualized volatility {vol}, Sharpe ratio {sharpe} and maximum drawdown {mdd}. "
        "No point-in-time benchmark was attached to this run, so returns and risk statistics are "
        "shown on an absolute basis."
    )


def returns_note(data: ReportData) -> str:
    return (
        "Monthly returns are compounded from daily net returns and include modelled transaction "
        "costs, financing, borrow and management fees. Calendar-year figures for the final year "
        "are year-to-date through the period end."
    )


def portfolio_commentary(data: ReportData) -> str:
    conc = data.concentration
    positions = conc.get("positions", data.holdings_count)
    longs = conc.get("long_positions", 0)
    shorts = conc.get("short_positions", 0)
    top10 = fmt_pct(conc.get("top10_pct_gross"))
    largest = fmt_pct(conc.get("largest_position_pct_nav"))
    if positions:
        return (
            f"As of {esc(str(data.latest_holdings_date or data.period_end))}, the book held "
            f"{positions} positions ({longs} long, {shorts} short) with top-10 concentration of "
            f"{top10} of gross exposure and a largest single position of {largest} of NAV. "
            "Composition reflects the latest simulated holdings after corporate actions and "
            "whole-share execution; the complete daily history is available in the data export."
        )
    return (
        "No holdings were captured on the final date. This can be a valid 100% cash or "
        "empty-weight run; see the exposure and cash sections for the portfolio state over time."
    )


def cash_definitions_html() -> str:
    return (
        "<b>Cash definitions.</b> <i>Operating</i> is the unrestricted <i>asset:cash</i> balance "
        "outside subaccounts. <i>Restricted collateral</i> is held in per-short ledger subaccounts "
        "(<i>asset:short_collateral:&lt;SYMBOL&gt;</i>) at <i>short_collateral_ratio</i> "
        "(default 102%) multiplied by short market value, marked daily and auto-funded from cash, "
        "parked cash or the revolver/margin facility when shorts move against the book. "
        "<i>Parked (swept)</i> is <i>asset:parked_cash</i>, swept daily from free operating cash "
        "and counted as liquid before borrowing or FX conversion. <i>Futures margin</i> is held "
        "in per-contract ledger subaccounts (<i>asset:futures_margin:&lt;SYMBOL&gt;</i>) for "
        "initial margin, with old-to-new contract transfers on roll and excess margin usable for "
        "variation margin. <i>Free / available</i> equals operating plus parked cash; <i>total "
        "cash</i> equals operating plus parked plus restricted collateral, with futures margin "
        "shown separately."
    )


def cash_commentary(data: ReportData) -> str:
    return (
        "Margin loans and short-sale collateral are settled daily in the ledger; interest on "
        "margin debt accrues at the policy rate plus the financing spread and is capitalised "
        "unless repaid from free cash above the configured floor. Futures margin earns no "
        "interest, and restricted collateral is not spendable."
    )


def methodology_items() -> list[tuple[str, str]]:
    return [
        (
            "Signal construction and data",
            "Strategy code is evaluated on capital-adjusted OHLC history with point-in-time index "
            "membership where applicable. Execution and accounting use raw prices, inferred split "
            "factors and entitlement-dated dividends fetched from Norgate Data into memory for "
            "each run. No vendor market-data history is stored in the application or embedded in "
            "this report.",
        ),
        (
            "Execution and transaction costs",
            "Whole-share equities and integer futures contracts are transacted at an end-of-day "
            "auction proxy with modelled spread, slippage and market impact, commissions, ADV "
            "participation caps and residual-order handling. Cash funding uses parked-cash "
            "disinvestment first, then FX conversion or margin borrowing where permitted.",
        ),
        (
            "Accounting, collateral and financing",
            "Every fill, dividend, split, financing accrual, FX revaluation, futures variation "
            "margin and short-collateral movement is posted to a double-entry ledger in base "
            "currency. Short positions require restricted collateral (default 102% of short "
            "market value), accrue borrow fees and pay short dividends. Free operating cash is "
            "swept daily into parked cash unless disabled; the default free-cash floor is 2% of "
            "NAV and leverage is permitted up to the configured gross cap.",
        ),
        (
            "Benchmark and attribution",
            "Where the universe is a point-in-time index with a Norgate index series, the strategy "
            "is compared with that index's price or total-return series aligned to the portfolio's "
            "NAV dates. Norgate provides index membership flags but not daily constituent weights, "
            "so comparison is index-level rather than a weighted attribution. All metrics are "
            "computed from net daily returns.",
        ),
    ]


def risk_items() -> list[tuple[str, str]]:
    return [
        (
            "Simulated performance",
            "Results are hypothetical, prepared with the benefit of hindsight and modelled "
            "assumptions; they are not indicative of future returns and may not be achievable in "
            "a live account.",
        ),
        (
            "Market, factor and short risk",
            "Long, short, leveraged and concentrated exposures can lose value rapidly. Short "
            "positions have potentially unlimited loss and require collateral that rises as "
            "prices move against them; factor crowding can amplify drawdowns.",
        ),
        (
            "Model and data risk",
            "Signals, execution, liquidity, borrow, financing, FX, corporate-action and "
            "point-in-time membership assumptions may differ from realised conditions or contain "
            "data errors.",
        ),
        (
            "Liquidity and capacity",
            "ADV caps, price filters and residual-order handling limit trading speed; larger "
            "mandates or stressed markets may experience greater slippage and delayed exits.",
        ),
        (
            "Financing and leverage",
            "Leverage and margin debt magnify gains and losses, accrue daily interest, and can "
            "trigger collateral calls or forced liquidation if cash buffers are depleted. "
            "Futures and FX positions involve margin, roll, basis and counterparty considerations.",
        ),
        (
            "Operational and implementation risk",
            "Trading systems, broker connectivity, data availability and reconciliation processes "
            "may fail or behave differently from the simulated model. A live paper-trading period "
            "and independent validation are recommended before capital is allocated.",
        ),
    ]


def governance_text(data: ReportData) -> str:
    return (
        "Before allocating capital, the Board should confirm the strategy's investment mandate, "
        "risk appetite, leverage and liquidity limits, benchmark suitability, operational "
        "ownership, broker arrangements, valuation and reconciliation controls, and the treatment "
        "of model changes. A live paper-trading period and independent validation of data, "
        "execution and accounting assumptions are recommended prior to any live capital "
        "allocation. The simulated reporting environment maintains a complete double-entry ledger "
        "and supports independent review of daily holdings, cash, collateral, financing and trade "
        "activity."
    )


def important_information_sections() -> list[tuple[str, str]]:
    return [
        (
            "Simulated / hypothetical performance",
            "This document is a simulated/hypothetical backtest prepared by Heimdall Portfolio "
            "Terminal for research and discussion purposes only. It does not represent the results "
            "of actual trading or the performance of any actual account. Simulated results are "
            "prepared with the benefit of hindsight and rely on modelled assumptions, including "
            "execution, liquidity, financing, FX, borrow, data and corporate-action assumptions, "
            "and may not be achievable in practice. Past or simulated performance is not a "
            "reliable indicator of future results.",
        ),
        (
            "No offer or advice",
            "This document does not constitute an offer, solicitation, or recommendation to buy or "
            "sell any security, derivative, fund or strategy, and does not constitute investment, "
            "tax, legal, regulatory or accounting advice. It is provided solely for the internal "
            "use of the addressee and should not be relied upon by any other person. Recipients "
            "should consult their own advisers before making any investment decision.",
        ),
        (
            "Data and third-party information",
            "Market data are sourced from Norgate Data through the local Norgate Data Updater and "
            "are used solely to generate the simulated results presented. Norgate Data is an "
            "independent third-party vendor and is not affiliated with, or an endorser of, the "
            "strategy or this report. No vendor market-data history is stored by the reporting "
            "application.",
        ),
        (
            "Limitations",
            "Results do not reflect taxes, actual broker commissions or fees that may apply, "
            "market impact beyond the model, or any changes to strategy rules after the backtest "
            "date. Target weights, cash buffers, leverage, collateral and borrow assumptions are "
            "model parameters and may require adjustment for a live mandate. Past or simulated "
            "drawdowns may differ materially from future drawdowns.",
        ),
        (
            "Definitions and methodology",
            "Returns are net of modelled commissions, spread, slippage and market impact, "
            "financing, borrow, management fees and other ledger expenses. Risk-free rate is set "
            "to 0% for Sharpe/Sortino and CAPM comparison metrics unless otherwise noted. "
            "Maximum drawdown is the largest peak-to-trough decline in net NAV; volatility is "
            "annualized from daily returns using 252 trading days. Historical VaR and CVaR are "
            "reported at the 95% daily confidence level.",
        ),
        (
            "Confidentiality",
            "This material is confidential and intended only for the Board of Directors, "
            "Investment Committee and their advisers. It may not be reproduced, distributed or "
            "published in whole or in part without prior written consent of the strategy sponsor. "
            "Report generated by Heimdall Portfolio Terminal.",
        ),
    ]


def committee_attention_items(data: ReportData) -> list[str]:
    items: list[str] = [
        "Note that all results are simulated / hypothetical and rely on modelled execution, "
        "financing, borrow and corporate-action assumptions."
    ]
    if not data.has_benchmark:
        items.append(
            "No point-in-time index benchmark is attached; performance is shown on an absolute "
            "basis and cannot be judged against a policy benchmark in this report."
        )
    loan = safe_float(data.exposure_stats.get("max_margin_loan"))
    gross = safe_float(data.exposure_stats.get("max_gross"))
    if (gross is not None and gross > 1.25) or (loan is not None and loan > 0):
        items.append(
            "The simulated book uses leverage or margin debt; confirm the risk budget, "
            "collateral mechanics and cash-buffer policy before any live allocation."
        )
    if data.concentration.get("short_positions", 0):
        items.append(
            "Short positions require collateral and can lose more than the initial investment; "
            "review borrow cost, liquidity and short-squeeze risk."
        )
    days = data.metric("trading_days") or len(data.nav)
    if days is not None and days < 252:
        items.append(
            "The review period is shorter than one year; annualized statistics may be unstable "
            "and should be treated as indicative only."
        )
    cap = (data.diagnostics or {}).get("execution_capacity") or {}
    if isinstance(cap, dict) and cap.get("capacity_limited"):
        avg_gross = safe_float(cap.get("avg_gross_exposure_pct_nav"))
        avg_cash = safe_float(cap.get("avg_cash_pct_nav"))
        items.append(
            "The book was only partly invested on average "
            f"({fmt_pct(avg_gross, 1)} gross exposure, {fmt_pct(avg_cash, 1)} cash); "
            "orders were clipped/expired by liquidity and ADV limits. Review mandate size, "
            "participation caps, residual expiry or the universe/liquidity filter."
        )
    if len(items) < 3:
        items.append(
            "Confirm mandate, risk appetite, liquidity limits and operational readiness; a live "
            "paper-trading validation period is recommended before capital is allocated."
        )
    return items
