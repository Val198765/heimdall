"""Norgate symbol -> IBKR contract mapping for paper trading.

Covers the asset classes in the current Norgate trial/path:
- Canadian equities: `.ca` suffix (e.g. `RY.ca`, `CCL.B.ca`) -> SMART Stock in CAD, primary
  exchange TSE (IBKR's Toronto code; share-class dots become spaces).
- US / other equities: plain ticker -> SMART Stock in USD (share-class dots become spaces).
- Futures: Norgate contract symbols like `ES-2026H` (market-year-month-code) -> IBKR Future
  with expiry YYYYMM, exchange/currency/multiplier taken from Norgate metadata.  Continuous
  futures (`&ES`) are signal-only and rejected for order routing.
- FX: 6-letter currency pairs like `CADUSD`/`USDCAD` -> IDEALPRO Forex.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from ib_async import Contract, Forex, Future, Stock

from app.accounting.instruments import AssetClass, Instrument

_MONTH_CODES = {
    "F": "01", "G": "02", "H": "03", "J": "04", "K": "05", "M": "06",
    "N": "07", "Q": "08", "U": "09", "V": "10", "X": "11", "Z": "12",
}
_FUTURES_RE = re.compile(r"^([A-Z0-9]+)-(\d{4})([FGHJKMNQUVXZ])$")
_CURRENCIES = {
    "USD", "CAD", "EUR", "GBP", "JPY", "AUD", "NZD", "CHF", "MXN", "HKD", "SGD",
    "NOK", "SEK", "DKK", "PLN", "CZK", "HUF", "ZAR", "BRL", "CLP", "CNY", "INR",
    "KRW", "TWD", "MYR", "TRY", "RUB",
}


def parse_futures_symbol(symbol: str) -> tuple[str, str] | None:
    """Return (market, YYYYMM) for a Norgate dated futures symbol, else None."""
    m = _FUTURES_RE.match(symbol.strip().upper())
    if not m:
        return None
    market, year, code = m.groups()
    return market, f"{year}{_MONTH_CODES[code]}"


def is_fx_pair(symbol: str) -> bool:
    up = symbol.strip().upper()
    return len(up) == 6 and up[:3] in _CURRENCIES and up[3:] in _CURRENCIES


_MONTH_CODE_BY_NUMBER = {int(month): code for code, month in _MONTH_CODES.items()}


def norgate_symbol_from_ib_contract(contract: Any) -> str:
    """Map an IBKR contract/position/order back to Heimdall's canonical Norgate symbol.

    Norgate symbols carry a `.ca` suffix for Canadian equities and use dots for share classes
    (`RY.ca`, `BRK.B`), while IBKR's contract API reports `RY` + currency CAD and `BRK B`.
    Dated futures resolve back to `ES-2026Z` from symbol + expiry so live positions reconcile
    against accounting-engine target weights. Falls back to the raw symbol for unknown types.
    """
    symbol = str(getattr(contract, "symbol", "") or "").strip()
    if not symbol:
        return ""
    sec_type = str(getattr(contract, "secType", "") or "").upper()
    currency = str(getattr(contract, "currency", "") or "").upper()
    if sec_type == "FUT" or parse_futures_symbol(symbol) is not None:
        expiry = str(getattr(contract, "lastTradeDateOrContractMonth", "") or "")
        match = re.match(r"^(\d{4})(\d{2})", expiry)
        if match:
            year, month = match.groups()
            code = _MONTH_CODE_BY_NUMBER.get(int(month))
            if code:
                return f"{symbol.upper()}-{year}{code}"
        return symbol
    if sec_type == "CASH":
        quote = currency or str(getattr(contract, "quoteCurrency", "") or "").upper()
        if len(symbol) == 3 and len(quote) == 3:
            return f"{symbol.upper()}{quote}"
        return symbol
    # Equities (STK, and the default when secType is absent): IBKR spaces -> Norgate dots.
    out = symbol.replace(" ", ".")
    if currency == "CAD" and not out.lower().endswith(".ca"):
        out += ".ca"
    return out


def ib_equity_symbol(symbol: str) -> tuple[str, bool]:
    """Strip a `.ca` suffix if present and convert share-class dots to IBKR spaces.

    Returns `(ib_symbol, is_canadian)`.
    """
    s = symbol.strip()
    is_ca = s.lower().endswith(".ca")
    if is_ca:
        s = s[:-3]
    return s.replace(".", " ").strip(), is_ca


def _future_contract(symbol: str, instrument: Instrument) -> Future:
    parsed = parse_futures_symbol(symbol)
    if parsed is None:
        raise ValueError(f"not a dated Norgate futures contract symbol: {symbol!r}")
    market, expiry = parsed
    if instrument.is_continuous:
        raise ValueError(f"continuous futures symbol {symbol!r} is not directly tradable")
    if not instrument.futures_market and not market:
        raise ValueError(f"missing futures market metadata for {symbol!r}")
    exchange = instrument.exchange or "SMART"
    multiplier = instrument.point_value
    if multiplier == multiplier.to_integral_value():
        multiplier_str = str(int(multiplier))
    else:
        multiplier_str = str(multiplier)
    return Future(
        symbol=instrument.futures_market or market,
        lastTradeDateOrContractMonth=expiry,
        exchange=exchange,
        multiplier=multiplier_str,
        currency=instrument.currency,
    )


def contract_from_norgate(
    symbol: str,
    *,
    instrument: Instrument | None = None,
    instrument_loader: Callable[[str], Instrument] | None = None,
) -> Contract:
    """Build an unqualified IBKR contract for a Norgate symbol.

    `instrument` (from Norgate metadata) is preferred; for dated futures without it a lazy
    `instrument_loader` is called to fetch exchange/currency/point value metadata.
    """
    symbol = symbol.strip()
    if not symbol:
        raise ValueError("empty symbol")
    if symbol.startswith("&"):
        raise ValueError(
            f"continuous futures symbol {symbol!r} is signal-only and cannot be routed to IBKR"
        )

    if instrument is not None:
        if instrument.is_continuous:
            raise ValueError(f"continuous instrument {symbol!r} is not directly tradable")
        if instrument.asset_class == AssetClass.FUTURE:
            return _future_contract(symbol, instrument)
        if instrument.asset_class == AssetClass.FX:
            pair = symbol.upper().replace("/", "")
            return Forex(pair=pair, exchange="IDEALPRO", currency=pair[3:6] if len(pair) == 6 else instrument.currency)
        ib_symbol, is_ca = ib_equity_symbol(symbol)
        exchange = (instrument.exchange or "").upper()
        # IBKR's exchange code for the Toronto Stock Exchange is "TSE" (not "TSX"); sending
        # "TSX" makes IBKR reject the contract with "destination or exchange is invalid".
        primary = "TSE" if (is_ca or exchange in ("TSX", "TSE") or instrument.currency == "CAD") else ""
        kwargs: dict[str, Any] = {"primaryExchange": primary} if primary else {}
        return Stock(ib_symbol, "SMART", instrument.currency, **kwargs)

    parsed = parse_futures_symbol(symbol)
    if parsed is not None:
        if instrument_loader is None:
            raise ValueError(
                f"futures contract {symbol!r} needs Norgate instrument metadata to map to IBKR"
            )
        inst = instrument_loader(symbol)
        if inst.asset_class != AssetClass.FUTURE:
            raise ValueError(f"Norgate metadata for {symbol!r} is not a futures instrument")
        return _future_contract(symbol, inst)

    if is_fx_pair(symbol):
        up = symbol.upper()
        return Forex(pair=up, exchange="IDEALPRO", currency=up[3:6])

    ib_symbol, is_ca = ib_equity_symbol(symbol)
    if is_ca:
        return Stock(ib_symbol, "SMART", "CAD", primaryExchange="TSE")
    return Stock(ib_symbol, "SMART", "USD")
