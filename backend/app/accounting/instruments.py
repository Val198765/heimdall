"""Instrument master for the accounting layer.

Metadata fields mirror what Norgate already exposes (currency, exchange, futures point value,
tick size and margin) -- the platform does not maintain its own vendor market-data database.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from decimal import Decimal
from typing import Any

from app.accounting.ledger import d


class AssetClass(str, Enum):
    EQUITY = "equity"
    FUTURE = "future"
    FX = "fx"
    CASH = "cash"


@dataclass(frozen=True)
class Instrument:
    symbol: str
    asset_class: AssetClass
    currency: str
    exchange: str = ""
    name: str = ""
    domicile: str = ""
    point_value: Decimal = Decimal("1")
    tick_size: Decimal = Decimal("0.01")
    initial_margin: Decimal = Decimal("0")
    maintenance_margin: Decimal = Decimal("0")
    lot_size: int = 1
    # True for Norgate continuous futures (symbols like `&ES`): valid for signals/analysis,
    # never directly tradable because there is no single contract/expiry behind them.
    is_continuous: bool = False
    # Optional Norgate identifiers useful for futures roll/expiry handling.
    futures_market: str = ""
    futures_session: str = ""
    last_trade_date: Any = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", self.symbol.strip())
        object.__setattr__(self, "currency", self.currency.strip().upper())
        if self.asset_class == AssetClass.FUTURE and self.point_value <= 0:
            raise ValueError(f"futures instrument {self.symbol} needs positive point_value")
        if len(self.currency) != 3:
            raise ValueError(f"invalid currency for {self.symbol}: {self.currency!r}")

    @property
    def is_future(self) -> bool:
        return self.asset_class == AssetClass.FUTURE

    @property
    def is_equity(self) -> bool:
        return self.asset_class == AssetClass.EQUITY

    def contract_notional(self, price: float | Decimal) -> Decimal:
        """Notional value of one contract/share in the instrument's local currency."""
        return d(price) * (self.point_value if self.is_future else Decimal("1"))

    def initial_margin_for(self, quantity: float | Decimal) -> Decimal:
        """Initial margin requirement in local currency.  For futures, `initial_margin` is per
        contract.  For equities it is treated as a percentage of notional (0 = no requirement)."""
        qty = abs(d(quantity))
        if self.is_future:
            return qty * self.initial_margin
        return Decimal("0")

    def maintenance_margin_for(self, quantity: float | Decimal) -> Decimal:
        """Maintenance margin requirement in local currency.  For futures, falls back to the
        initial margin when no separate maintenance figure is available so a missing vendor
        field never makes the whole initial margin spendable."""
        qty = abs(d(quantity))
        if self.is_future:
            mm = self.maintenance_margin if self.maintenance_margin > 0 else self.initial_margin
            return qty * mm
        return Decimal("0")

    @classmethod
    def from_norgate(cls, symbol: str, metadata: dict[str, Any]) -> Instrument:
        """Build from a dict shaped like the fields returned by `NorgateLiveSource.instrument()`."""
        raw_class = str(metadata.get("asset_class", "equity")).lower()
        if raw_class in ("future", "futures", "continuous_future", "continuous futures"):
            asset_class = AssetClass.FUTURE
        elif raw_class == "fx":
            asset_class = AssetClass.FX
        elif raw_class == "cash":
            asset_class = AssetClass.CASH
        else:
            asset_class = AssetClass.EQUITY
        return cls(
            symbol=symbol,
            asset_class=asset_class,
            currency=str(metadata.get("currency") or "USD"),
            exchange=str(metadata.get("exchange") or ""),
            name=str(metadata.get("name") or ""),
            domicile=str(metadata.get("domicile") or ""),
            point_value=d(metadata.get("point_value") or 1),
            tick_size=d(metadata.get("tick_size") or 0.01),
            initial_margin=d(metadata.get("initial_margin") or 0),
            maintenance_margin=d(metadata.get("maintenance_margin") or 0),
            lot_size=int(metadata.get("lot_size") or 1),
            is_continuous=bool(metadata.get("is_continuous", False)),
            futures_market=str(metadata.get("futures_market") or ""),
            futures_session=str(metadata.get("futures_session") or ""),
            last_trade_date=metadata.get("last_trade_date"),
        )


class InstrumentMaster:
    def __init__(self, instruments: dict[str, Instrument] | None = None):
        self._instruments: dict[str, Instrument] = dict(instruments or {})

    def register(self, instrument: Instrument) -> None:
        self._instruments[instrument.symbol] = instrument

    def get(self, symbol: str) -> Instrument:
        if symbol not in self._instruments:
            raise KeyError(f"instrument {symbol!r} is not registered")
        return self._instruments[symbol]

    def __contains__(self, symbol: str) -> bool:
        return symbol in self._instruments

    def __getitem__(self, symbol: str) -> Instrument:
        return self.get(symbol)

    def symbols(self) -> list[str]:
        return sorted(self._instruments)

    def as_dict(self) -> dict[str, Instrument]:
        return dict(self._instruments)
