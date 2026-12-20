"""Portfolio accounting kernel: multi-currency double-entry ledger, execution modelling and a
ledger-backed backtest simulator.

This package is the authoritative return/accounting engine for every product run: realistic
cash, FX, margin, futures and auction execution accounting all go through here.
"""

from app.accounting.execution import (
    ExecutionConfig,
    Fill,
    OrderRequest,
    RejectedOrder,
    compute_adv,
    execute_orders,
    plan_target_orders,
)
from app.accounting.instruments import AssetClass, Instrument, InstrumentMaster
from app.accounting.ledger import (
    JournalEntry,
    Ledger,
    Posting,
    account_type,
    d,
)
from app.accounting.simulator import (
    AccountingBacktestEngine,
    InsufficientCashError,
    SimulationConfig,
    SimulationResult,
)
from app.accounting.store import LedgerStore

__all__ = [
    "AssetClass",
    "ExecutionConfig",
    "Fill",
    "Instrument",
    "InstrumentMaster",
    "JournalEntry",
    "Ledger",
    "LedgerStore",
    "OrderRequest",
    "Posting",
    "RejectedOrder",
    "AccountingBacktestEngine",
    "InsufficientCashError",
    "SimulationConfig",
    "SimulationResult",
    "account_type",
    "compute_adv",
    "d",
    "execute_orders",
    "plan_target_orders",
]
