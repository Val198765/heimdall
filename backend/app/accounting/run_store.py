"""Latest-run artifacts for daily holdings, ledger browsing and exports.

Only the most recent run is kept (each new run replaces the previous one) because strategies
are saved in the library and can be recomputed any time; there is no run-history archive.
Only app-owned accounting/trade/position/ledger records are stored -- never raw Norgate data.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from app.accounting.performance import compute_return_metrics
from app.core.atomic_store import write_text_atomic  # noqa: F401 (kept for API parity)

RUNS_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "accounting_runs.sqlite"
_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    base_currency TEXT,
    summary_json TEXT NOT NULL,
    diagnostics_json TEXT,
    settings_json TEXT,
    request_json TEXT,
    result_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS holdings (
    run_id TEXT NOT NULL, date TEXT NOT NULL, symbol TEXT NOT NULL, asset_class TEXT,
    side TEXT, quantity REAL, currency TEXT, price_local REAL, fx_rate REAL,
    market_value_local REAL, market_value_base REAL, weight REAL, carrying_base REAL
);
CREATE INDEX IF NOT EXISTS idx_holdings_run_date ON holdings(run_id, date);
CREATE TABLE IF NOT EXISTS cash_history (
    run_id TEXT NOT NULL, date TEXT NOT NULL, currency TEXT NOT NULL,
    operating_cash REAL, parked_cash REAL, restricted_cash REAL, free_cash REAL,
    fx_rate REAL, total_base REAL, futures_margin_cash REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_cash_run_date ON cash_history(run_id, date);
CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, date TEXT, event TEXT, symbol TEXT,
    payload_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_run_date ON events(run_id, date);
CREATE TABLE IF NOT EXISTS fills (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, date TEXT, symbol TEXT, side TEXT,
    quantity REAL, close_price REAL, fill_price REAL, notional_local REAL,
    commission_local REAL, currency TEXT, participation REAL, total_bps REAL,
    asset_class TEXT, order_reason TEXT
);
CREATE TABLE IF NOT EXISTS rejected (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, date TEXT, symbol TEXT, side TEXT,
    requested_quantity REAL, reason TEXT, target_weight REAL
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    run_id TEXT NOT NULL, entry_id INTEGER NOT NULL, date TEXT NOT NULL,
    description TEXT, reference TEXT, metadata_json TEXT,
    PRIMARY KEY (run_id, entry_id)
);
CREATE INDEX IF NOT EXISTS idx_ledger_run_date ON ledger_entries(run_id, date);
CREATE TABLE IF NOT EXISTS postings (
    run_id TEXT NOT NULL, entry_id INTEGER NOT NULL, sequence INTEGER NOT NULL,
    account TEXT NOT NULL, amount REAL, currency TEXT, base_amount REAL, fx_rate REAL
);
CREATE INDEX IF NOT EXISTS idx_postings_run_entry ON postings(run_id, entry_id);
CREATE INDEX IF NOT EXISTS idx_postings_run_account ON postings(run_id, account);
"""


def _connect() -> sqlite3.Connection:
    RUNS_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(RUNS_DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    # Lightweight migration for existing latest-run DBs created before per-contract margin.
    cols = {row[1] for row in conn.execute("PRAGMA table_info(cash_history)").fetchall()}
    if "futures_margin_cash" not in cols:
        conn.execute("ALTER TABLE cash_history ADD COLUMN futures_margin_cash REAL DEFAULT 0")
    return conn


def _metrics_from_nav(nav: list[dict]) -> dict[str, Any]:
    if not nav:
        return {}
    values = [float(p["nav"]) for p in nav]
    returns = pd.Series(values, dtype=float).pct_change().dropna()
    metrics = compute_return_metrics(returns)
    metrics["total_return"] = values[-1] / values[0] - 1.0 if values[0] else None
    metrics["trading_days"] = len(values)
    return metrics


def save_run(
    result,
    *,
    kind: str,
    name: str,
    serialized: dict[str, Any],
    request: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
) -> str:
    """Persist the latest run result and its detailed artifacts; returns run_id.

    Previous run rows are removed in the same transaction so the SQLite file never grows as
    an unbounded history archive.
    """
    run_id = uuid.uuid4().hex[:12]
    created_at = datetime.now(timezone.utc).isoformat()
    summary = {
        **serialized.get("summary", {}),
        **_metrics_from_nav(serialized.get("nav", [])),
    }
    summary["ledger_balanced"] = serialized.get("trial_balance", {}).get("balanced")
    summary["cost_totals"] = serialized.get("cost_totals", {})
    with _lock:
        conn = _connect()
        try:
            # Keep only the latest run's artifacts (strategies are the durable library; runs
            # are reproducible by rerunning).
            for table in (
                "postings", "ledger_entries", "fills", "rejected", "events",
                "cash_history", "holdings", "runs",
            ):
                conn.execute(f"DELETE FROM {table}")
            conn.execute(
                "INSERT INTO runs(run_id, created_at, kind, name, base_currency, summary_json, "
                "diagnostics_json, settings_json, request_json, result_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, created_at, kind, name,
                    serialized.get("trial_balance", {}).get("base_currency"),
                    json.dumps(summary, default=str),
                    json.dumps(serialized.get("diagnostics", {}), default=str),
                    json.dumps(settings or {}, default=str),
                    json.dumps(request or {}, default=str),
                    json.dumps(serialized, default=str),
                ),
            )
            holdings = getattr(result, "holdings_history", None)
            if isinstance(holdings, pd.DataFrame) and not holdings.empty:
                conn.executemany(
                    "INSERT INTO holdings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            run_id, str(r.get("date")), str(r.get("symbol")),
                            r.get("asset_class"), r.get("side"), float(r.get("quantity", 0.0)),
                            r.get("currency"), float(r.get("price_local", 0.0)),
                            float(r.get("fx_rate", 1.0)), float(r.get("market_value_local", 0.0)),
                            float(r.get("market_value_base", 0.0)), float(r.get("weight", 0.0)),
                            float(r.get("carrying_base", 0.0)),
                        )
                        for r in holdings.to_dict("records")
                    ],
                )
            cash_hist = getattr(result, "cash_history", None)
            if isinstance(cash_hist, pd.DataFrame) and not cash_hist.empty:
                conn.executemany(
                    "INSERT INTO cash_history VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            run_id, str(r.get("date")), str(r.get("currency")),
                            float(r.get("operating_cash", 0.0)), float(r.get("parked_cash", 0.0)),
                            float(r.get("restricted_cash", 0.0)), float(r.get("free_cash", 0.0)),
                            float(r.get("fx_rate", 1.0)), float(r.get("total_base", 0.0)),
                            float(r.get("futures_margin_cash", 0.0)),
                        )
                        for r in cash_hist.to_dict("records")
                    ],
                )
            # Persist the full event timeline (the inline HTTP response may be capped for size);
            # events such as later index_removal_exit annotations and daily financing summaries
            # must remain available through /runs/{id}/events, exports and MCP reads.
            full_events = getattr(result, "events", None)
            events = full_events if isinstance(full_events, list) else (serialized.get("events", []) or [])
            conn.executemany(
                "INSERT INTO events VALUES (?,?,?,?,?,?)",
                [
                    (
                        run_id, i, str(e.get("date", "")), str(e.get("event", "")),
                        str(e.get("symbol") or e.get("from") or ""), json.dumps(e, default=str),
                    )
                    for i, e in enumerate(events)
                ],
            )
            fills = serialized.get("fills", []) or []
            conn.executemany(
                "INSERT INTO fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        run_id, i, f.get("date"), f.get("symbol"), f.get("side"),
                        float(f.get("quantity", 0.0)), float(f.get("close_price", 0.0)),
                        float(f.get("fill_price", 0.0)), float(f.get("notional_local", 0.0)),
                        float(f.get("commission_local", 0.0)), f.get("currency"),
                        float(f.get("participation", 0.0)), float(f.get("total_bps", 0.0)),
                        f.get("asset_class"), f.get("order_reason", ""),
                    )
                    for i, f in enumerate(fills)
                ],
            )
            rejected = serialized.get("rejected", []) or []
            conn.executemany(
                "INSERT INTO rejected VALUES (?,?,?,?,?,?,?,?)",
                [
                    (
                        run_id, i, r.get("date"), r.get("symbol"), r.get("side"),
                        float(r.get("requested_quantity", 0.0)), r.get("reason"),
                        float(r.get("target_weight", 0.0)),
                    )
                    for i, r in enumerate(rejected)
                ],
            )
            entry_rows = []
            posting_rows = []
            for entry in result.ledger.entries:
                entry_rows.append(
                    (
                        run_id, entry.id, entry.date.isoformat(), entry.description,
                        entry.reference, json.dumps(entry.metadata or {}, default=str),
                    )
                )
                for i, p in enumerate(entry.postings):
                    posting_rows.append(
                        (
                            run_id, entry.id, i, p.account, float(p.amount), p.currency,
                            float(p.base_amount), float(p.fx_rate),
                        )
                    )
            conn.executemany("INSERT INTO ledger_entries VALUES (?,?,?,?,?,?)", entry_rows)
            conn.executemany("INSERT INTO postings VALUES (?,?,?,?,?,?,?,?)", posting_rows)
            conn.commit()
        finally:
            conn.close()
    return run_id


def get_run(run_id: str) -> dict[str, Any] | None:
    if not RUNS_DB_PATH.exists():
        return None
    conn = _connect()
    try:
        r = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if r is None:
            return None
        return {
            "run_id": r["run_id"], "created_at": r["created_at"], "kind": r["kind"],
            "name": r["name"], "base_currency": r["base_currency"],
            "summary": json.loads(r["summary_json"]),
            "diagnostics": json.loads(r["diagnostics_json"] or "{}"),
            "settings": json.loads(r["settings_json"] or "{}"),
            "request": json.loads(r["request_json"] or "{}"),
            "result": {**json.loads(r["result_json"]), "run_id": r["run_id"]},
        }
    finally:
        conn.close()


def latest_run_id() -> str | None:
    """Return the id of the stored latest run, or None if no run has been saved yet."""
    if not RUNS_DB_PATH.exists():
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT run_id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        return row[0] if row is not None else None
    finally:
        conn.close()


def get_latest_run() -> dict[str, Any] | None:
    """Return the full stored latest run (same shape as `get_run`), or None if absent."""
    run_id = latest_run_id()
    if run_id is None:
        return None
    return get_run(run_id)


def get_holdings(run_id: str, date_str: str | None = None) -> dict[str, Any]:
    if not RUNS_DB_PATH.exists():
        return {"dates": [], "date": None, "positions": [], "cash": [], "margin": {}}
    conn = _connect()
    try:
        dates = [r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM holdings WHERE run_id = ? ORDER BY date", (run_id,)
        ).fetchall()]
        cash_dates = [r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM cash_history WHERE run_id = ? ORDER BY date", (run_id,)
        ).fetchall()]
        all_dates = sorted(set(dates) | set(cash_dates))
        if not all_dates:
            return {"dates": [], "date": None, "positions": [], "cash": [], "margin": {}}
        target = date_str if date_str in all_dates else all_dates[-1]
        positions = [
            dict(r) for r in conn.execute(
                "SELECT symbol, asset_class, side, quantity, currency, price_local, fx_rate, "
                "market_value_local, market_value_base, weight, carrying_base "
                "FROM holdings WHERE run_id = ? AND date = ? ORDER BY ABS(market_value_base) DESC",
                (run_id, target),
            ).fetchall()
        ]
        cash = []
        for r in conn.execute(
            "SELECT currency, operating_cash, parked_cash, restricted_cash, free_cash, "
            "fx_rate, total_base, futures_margin_cash FROM cash_history "
            "WHERE run_id = ? AND date = ?",
            (run_id, target),
        ).fetchall():
            c = dict(r)
            operating = float(c.get("operating_cash", 0.0))
            parked = float(c.get("parked_cash", 0.0))
            restricted = float(c.get("restricted_cash", 0.0))
            margin_cash = float(c.get("futures_margin_cash", 0.0) or 0.0)
            # Ledger-backed definitions:
            # operating = unrestricted asset:cash balance
            # restricted = per-short asset:short_collateral subaccounts (ring-fenced)
            # free_cash = operating + parked (available for trading/FX/margin)
            # total_cash = operating + parked + restricted (cash & equivalents)
            c["operating_cash"] = operating
            c["unrestricted_operating_cash"] = operating
            c["parked_cash"] = parked
            c["restricted_cash"] = restricted
            c["futures_margin_cash"] = margin_cash
            c["free_cash"] = operating + parked
            c["total_cash"] = operating + parked + restricted
            c["total_cash_base"] = float(c.get("total_base", 0.0))
            cash.append(c)
        fx_by_ccy = {str(c["currency"]): float(c.get("fx_rate", 1.0) or 1.0) for c in cash}
        subaccounts = []
        for r in conn.execute(
            "SELECT p.account, p.currency, SUM(p.amount) AS balance_local "
            "FROM postings p JOIN ledger_entries e "
            "ON e.run_id = p.run_id AND e.entry_id = p.entry_id "
            "WHERE e.run_id = ? AND e.date <= ? AND "
            "(p.account LIKE 'asset:short_collateral:%' OR p.account LIKE 'asset:futures_margin:%') "
            "GROUP BY p.account, p.currency "
            "HAVING ABS(SUM(p.amount)) > 1e-9 ORDER BY p.account",
            (run_id, target),
        ).fetchall():
            account = str(r["account"])
            ccy = str(r["currency"])
            kind = "short_collateral" if account.startswith("asset:short_collateral:") else "futures_margin"
            symbol = account.split(":", 2)[2] if account.count(":") >= 2 else account
            bal = float(r["balance_local"])
            subaccounts.append({
                "kind": kind, "symbol": symbol, "account": account, "currency": ccy,
                "balance_local": bal,
                "balance_base": bal * fx_by_ccy.get(ccy, 1.0),
            })
        run = conn.execute("SELECT result_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        margin = {}
        if run is not None:
            result = json.loads(run["result_json"])
            for row in result.get("exposure", []):
                if row.get("date") == target:
                    margin = row
                    break
        return {
            "dates": all_dates, "date": target, "positions": positions, "cash": cash,
            "cash_subaccounts": subaccounts, "margin": margin,
        }
    finally:
        conn.close()


def get_ledger(
    run_id: str,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    account: str | None = None,
    page: int = 1,
    page_size: int = 100,
) -> dict[str, Any]:
    if not RUNS_DB_PATH.exists():
        return {"entries": [], "total": 0, "page": page, "page_size": page_size}
    page = max(1, page)
    page_size = max(1, min(page_size, 500))
    conn = _connect()
    try:
        where = ["run_id = ?"]
        params: list[Any] = [run_id]
        if date_from:
            where.append("date >= ?")
            params.append(date_from)
        if date_to:
            where.append("date <= ?")
            params.append(date_to)
        if account:
            where.append("entry_id IN (SELECT entry_id FROM postings WHERE run_id = ? AND account LIKE ?)")
            params.extend([run_id, f"{account}%"])
        clause = " AND ".join(where)
        total = conn.execute(f"SELECT COUNT(*) FROM ledger_entries WHERE {clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT entry_id, date, description, reference, metadata_json FROM ledger_entries "
            f"WHERE {clause} ORDER BY date, entry_id LIMIT ? OFFSET ?",
            [*params, page_size, (page - 1) * page_size],
        ).fetchall()
        entry_ids = [r["entry_id"] for r in rows]
        postings_by_entry: dict[int, list[dict]] = {}
        if entry_ids:
            placeholders = ",".join("?" for _ in entry_ids)
            for p in conn.execute(
                f"SELECT entry_id, sequence, account, amount, currency, base_amount, fx_rate "
                f"FROM postings WHERE run_id = ? AND entry_id IN ({placeholders}) "
                f"ORDER BY entry_id, sequence",
                [run_id, *entry_ids],
            ):
                postings_by_entry.setdefault(p["entry_id"], []).append({
                    "account": p["account"], "amount": p["amount"], "currency": p["currency"],
                    "base_amount": p["base_amount"], "fx_rate": p["fx_rate"],
                })
        entries = [
            {
                "entry_id": r["entry_id"], "date": r["date"], "description": r["description"],
                "reference": r["reference"], "metadata": json.loads(r["metadata_json"] or "{}"),
                "postings": postings_by_entry.get(r["entry_id"], []),
            }
            for r in rows
        ]
        accounts = [r[0] for r in conn.execute(
            "SELECT DISTINCT account FROM postings WHERE run_id = ? ORDER BY account", (run_id,)
        ).fetchall()]
        return {
            "entries": entries, "total": int(total), "page": page, "page_size": page_size,
            "accounts": accounts,
        }
    finally:
        conn.close()


def get_events(run_id: str) -> list[dict[str, Any]]:
    if not RUNS_DB_PATH.exists():
        return []
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT seq, date, event, symbol, payload_json FROM events WHERE run_id = ? ORDER BY seq",
            (run_id,),
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]
    finally:
        conn.close()


def get_trades(run_id: str) -> dict[str, Any]:
    if not RUNS_DB_PATH.exists():
        return {"fills": [], "rejected": []}
    conn = _connect()
    try:
        fills = [dict(r) for r in conn.execute(
            "SELECT date, symbol, side, quantity, close_price, fill_price, notional_local, "
            "commission_local, currency, participation, total_bps, asset_class, order_reason "
            "FROM fills WHERE run_id = ? ORDER BY seq", (run_id,),
        ).fetchall()]
        rejected = [dict(r) for r in conn.execute(
            "SELECT date, symbol, side, requested_quantity, reason, target_weight "
            "FROM rejected WHERE run_id = ? ORDER BY seq", (run_id,),
        ).fetchall()]
        return {"fills": fills, "rejected": rejected}
    finally:
        conn.close()


def export_frames(run_id: str) -> dict[str, pd.DataFrame]:
    """Return DataFrames for export/reporting (empty dict items if missing)."""
    if not RUNS_DB_PATH.exists():
        return {}
    conn = _connect()
    try:
        run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if run is None:
            return {}
        result = json.loads(run["result_json"])
        summary = json.loads(run["summary_json"])
        summary_df = pd.DataFrame([
            {"metric": k, "value": v if not isinstance(v, (dict, list)) else json.dumps(v)}
            for k, v in {**summary, **{"run_id": run_id, "name": run["name"], "kind": run["kind"],
                                     "created_at": run["created_at"],
                                     "base_currency": run["base_currency"]}}.items()
        ])
        nav_df = pd.DataFrame(result.get("nav", []))
        returns_df = pd.DataFrame(result.get("returns", []))
        holdings_df = pd.DataFrame([dict(r) for r in conn.execute(
            "SELECT * FROM holdings WHERE run_id = ? ORDER BY date, symbol", (run_id,)
        ).fetchall()])
        cash_df = pd.DataFrame([dict(r) for r in conn.execute(
            "SELECT * FROM cash_history WHERE run_id = ? ORDER BY date, currency", (run_id,)
        ).fetchall()])
        if not cash_df.empty:
            if "futures_margin_cash" not in cash_df.columns:
                cash_df["futures_margin_cash"] = 0.0
            cash_df["unrestricted_operating_cash"] = cash_df["operating_cash"]
            cash_df["free_cash"] = cash_df["operating_cash"] + cash_df["parked_cash"]
            cash_df["total_cash"] = (
                cash_df["operating_cash"] + cash_df["parked_cash"] + cash_df["restricted_cash"]
            )
            cash_df["total_cash_base"] = cash_df["total_base"]
        events_df = pd.DataFrame([json.loads(r["payload_json"]) for r in conn.execute(
            "SELECT payload_json FROM events WHERE run_id = ? ORDER BY seq", (run_id,)
        ).fetchall()])
        fills_df = pd.DataFrame([dict(r) for r in conn.execute(
            "SELECT date, symbol, side, quantity, close_price, fill_price, notional_local, "
            "commission_local, currency, participation, total_bps, asset_class, order_reason "
            "FROM fills WHERE run_id = ? ORDER BY seq", (run_id,)
        ).fetchall()])
        rejected_df = pd.DataFrame([dict(r) for r in conn.execute(
            "SELECT date, symbol, side, requested_quantity, reason, target_weight "
            "FROM rejected WHERE run_id = ? ORDER BY seq", (run_id,)
        ).fetchall()])
        ledger_rows = []
        for r in conn.execute(
            "SELECT e.entry_id, e.date, e.description, e.reference, e.metadata_json, "
            "p.sequence, p.account, p.amount, p.currency, p.base_amount, p.fx_rate "
            "FROM ledger_entries e JOIN postings p ON p.run_id = e.run_id AND p.entry_id = e.entry_id "
            "WHERE e.run_id = ? ORDER BY e.date, e.entry_id, p.sequence", (run_id,)
        ).fetchall():
            ledger_rows.append({
                "entry_id": r["entry_id"], "date": r["date"], "description": r["description"],
                "reference": r["reference"], "account": r["account"], "amount": r["amount"],
                "currency": r["currency"], "base_amount": r["base_amount"], "fx_rate": r["fx_rate"],
            })
        ledger_df = pd.DataFrame(ledger_rows)
        tb_rows = result.get("trial_balance", {}).get("rows", [])
        trial_df = pd.DataFrame(tb_rows)
        exposure_df = pd.DataFrame(result.get("exposure", []))
        frames = {
            "summary": summary_df,
            "nav": nav_df,
            "returns": returns_df,
            "exposure": exposure_df,
            "holdings": holdings_df,
            "cash_history": cash_df,
            "events": events_df,
            "fills": fills_df,
            "rejected": rejected_df,
            "ledger": ledger_df,
            "trial_balance": trial_df,
        }
        benchmark = result.get("benchmark") or {}
        if benchmark.get("nav"):
            bm_df = pd.DataFrame(benchmark.get("nav", [])).rename(
                columns={"nav": "benchmark_nav"}
            )
            if bm_df.empty:
                bm_df = pd.DataFrame(columns=["date", "benchmark_nav"])
            port_df = pd.DataFrame(result.get("nav", [])).rename(
                columns={"nav": "portfolio_nav"}
            )
            if not port_df.empty and not bm_df.empty:
                frames["benchmark"] = port_df.merge(bm_df, on="date", how="outer").sort_values("date")
            else:
                frames["benchmark"] = bm_df
        return frames
    finally:
        conn.close()
