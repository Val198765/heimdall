"""IBKR contract mapping + multi-currency account summary tests."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.accounting.instruments import AssetClass, Instrument
from app.live.contracts import (
    contract_from_norgate,
    ib_equity_symbol,
    is_fx_pair,
    norgate_symbol_from_ib_contract,
    parse_futures_symbol,
)
from app.live.ibkr_client import IBKRClient, summarize_account_rows


def test_parse_futures_and_fx_helpers():
    assert parse_futures_symbol("ES-2026H") == ("ES", "202603")
    assert parse_futures_symbol("GC-2026G") == ("GC", "202602")
    assert parse_futures_symbol("&ES") is None
    assert parse_futures_symbol("RY.ca") is None
    assert is_fx_pair("CADUSD") is True
    assert is_fx_pair("USDCAD") is True
    assert is_fx_pair("AAPL") is False
    assert ib_equity_symbol("RY.ca") == ("RY", True)
    assert ib_equity_symbol("CCL.B.ca") == ("CCL B", True)
    assert ib_equity_symbol("BRK.B") == ("BRK B", False)


def test_equity_contract_mapping_canadian_us_and_share_class():
    ca = contract_from_norgate("RY.ca")
    assert ca.secType == "STK"
    assert ca.symbol == "RY"
    assert ca.currency == "CAD"
    assert ca.exchange == "SMART"
    assert ca.primaryExchange == "TSE"

    ccl = contract_from_norgate("CCL.B.ca")
    assert ccl.symbol == "CCL B"
    assert ccl.currency == "CAD"

    us = contract_from_norgate("AAPL")
    assert us.secType == "STK"
    assert us.symbol == "AAPL"
    assert us.currency == "USD"
    assert us.exchange == "SMART"


def test_futures_contract_uses_norgate_metadata_and_rejects_continuous():
    inst = Instrument(
        symbol="ES-2026H", asset_class=AssetClass.FUTURE, currency="USD", exchange="CME",
        point_value=Decimal("50"), tick_size=Decimal("0.25"), initial_margin=Decimal("16060"),
        futures_market="ES", futures_session="ES",
    )
    fut = contract_from_norgate("ES-2026H", instrument=inst)
    assert fut.secType == "FUT"
    assert fut.symbol == "ES"
    assert fut.lastTradeDateOrContractMonth == "202603"
    assert fut.exchange == "CME"
    assert fut.multiplier == "50"
    assert fut.currency == "USD"

    cont = Instrument(
        symbol="&ES", asset_class=AssetClass.FUTURE, currency="USD", exchange="CME",
        point_value=Decimal("50"), futures_market="ES", is_continuous=True,
    )
    with pytest.raises(ValueError, match="continuous"):
        contract_from_norgate("&ES", instrument=cont)
    with pytest.raises(ValueError, match="continuous"):
        contract_from_norgate("&ES")

    # Lazy loader resolves metadata when only the symbol is supplied.
    seen: list[str] = []

    def loader(sym: str) -> Instrument:
        seen.append(sym)
        return inst

    loaded = contract_from_norgate("ES-2026H", instrument_loader=loader)
    assert loaded.symbol == "ES" and seen == ["ES-2026H"]
    with pytest.raises(ValueError, match="needs Norgate instrument metadata"):
        contract_from_norgate("ES-2026H")


def test_fx_contract_mapping():
    fx = contract_from_norgate("CADUSD")
    assert fx.secType == "CASH"
    assert fx.symbol == "CAD"
    assert fx.exchange == "IDEALPRO"
    assert fx.currency == "USD"
    assert fx.pair() == "CADUSD"


def test_ibkr_client_qualify_maps_symbols_and_rejects_unresolved():
    class FakeIB:
        def __init__(self, con_id=123):
            self.con_id = con_id
            self.contracts = []

        def qualifyContracts(self, contract):
            self.contracts.append(contract)
            if self.con_id:
                contract.conId = self.con_id
                return [contract]
            return [contract]

    client = object.__new__(IBKRClient)
    client.ib = FakeIB()
    q = client.qualify("RY.ca")
    assert q.symbol == "RY" and q.currency == "CAD" and q.conId == 123
    assert client.ib.contracts[-1].secType == "STK"

    client.ib = FakeIB(con_id=0)
    with pytest.raises(ValueError, match="could not qualify"):
        client.qualify("RY.ca")


def test_summarize_account_rows_keeps_base_currency_values_and_all_cash():
    rows = [
        SimpleNamespace(tag="NetLiquidation", currency="CAD", value="150000.0"),
        SimpleNamespace(tag="BuyingPower", currency="CAD", value="300000.0"),
        SimpleNamespace(tag="TotalCashValue", currency="CAD", value="50000.0"),
        SimpleNamespace(tag="TotalCashValue", currency="USD", value="20000.0"),
        SimpleNamespace(tag="NetLiquidation", currency="USD", value="110000.0"),
        SimpleNamespace(tag="Cushion", currency="", value="0.5"),
    ]
    base, values, cash = summarize_account_rows(rows)
    assert base == "CAD"
    assert values["NetLiquidation"] == 150000.0  # base currency wins, not USD duplicate
    assert values["BuyingPower"] == 300000.0
    assert values["Cushion"] == 0.5
    assert cash == {"CAD": 50000.0, "USD": 20000.0}


def test_ib_contract_symbols_normalize_back_to_norgate_convention():
    # Canadian equity: IBKR keeps symbol RY + CAD, Norgate uses RY.ca.
    assert norgate_symbol_from_ib_contract(
        SimpleNamespace(secType="STK", symbol="RY", currency="CAD")
    ) == "RY.ca"
    # Share class: IBKR spaces -> Norgate dots.
    assert norgate_symbol_from_ib_contract(
        SimpleNamespace(secType="STK", symbol="BRK B", currency="USD")
    ) == "BRK.B"
    assert norgate_symbol_from_ib_contract(
        SimpleNamespace(secType="STK", symbol="CCL B", currency="CAD")
    ) == "CCL.B.ca"
    # Dated future back from expiry (YYYYMM or YYYYMMDD).
    assert norgate_symbol_from_ib_contract(
        SimpleNamespace(secType="FUT", symbol="ES", currency="USD", lastTradeDateOrContractMonth="202612")
    ) == "ES-2026Z"
    assert norgate_symbol_from_ib_contract(
        SimpleNamespace(secType="FUT", symbol="ES", currency="USD", lastTradeDateOrContractMonth="20261218")
    ) == "ES-2026Z"
    # FX pair reconstructed from base symbol + quote currency.
    assert norgate_symbol_from_ib_contract(
        SimpleNamespace(secType="CASH", symbol="CAD", currency="USD")
    ) == "CADUSD"


def test_ibkr_order_type_is_moc_for_equities_and_mkt_for_futures_fx():
    assert IBKRClient._order_type_for_symbol("RY.ca") == "MOC"
    assert IBKRClient._order_type_for_symbol("AAPL") == "MOC"
    assert IBKRClient._order_type_for_symbol("ES-2027H") == "MKT"
    assert IBKRClient._order_type_for_symbol("CADUSD") == "MKT"
