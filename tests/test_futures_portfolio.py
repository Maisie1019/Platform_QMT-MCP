"""Futures use variation PnL and margin, never a stock principal cash debit."""

import pytest

from src.futures.portfolio import ContractSpec, FuturesPortfolio


def spec():
    return ContractSpec('CU2610.SHF', multiplier=5., margin_rate=0.2,
                        commission_rate=0., fee_per_lot=2.)


def test_one_lot_reserves_margin_without_spending_notional():
    account = FuturesPortfolio(10000.)
    account.trade(spec(), 1, 100.)
    assert account.equity == 9998.
    assert account.margin({'CU2610.SHF': spec()}) == 100.
    account.mark({'CU2610.SHF': 110.}, {'CU2610.SHF': spec()})
    assert account.equity == 10048.
    assert account.available({'CU2610.SHF': spec()}) == 9938.


def test_close_releases_margin_and_charges_once():
    account = FuturesPortfolio(10000.)
    account.trade(spec(), 1, 100.)
    account.trade(spec(), -1, 110.)
    assert account.equity == 10046.
    assert account.positions == {}


@pytest.mark.parametrize('quantity', [True, 0, 0.5, -1])
def test_invalid_open_and_short_positions_are_rejected(quantity):
    account = FuturesPortfolio(10000.)
    with pytest.raises(ValueError):
        account.trade(spec(), quantity, 100.)


def test_margin_failure_is_atomic():
    account = FuturesPortfolio(100.)
    with pytest.raises(ValueError, match='margin'):
        account.trade(spec(), 2, 100.)
    assert account.positions == {}
    assert account.equity == 100.


def test_margin_includes_all_other_contracts():
    account = FuturesPortfolio(180.)
    account.trade(spec(), 1, 100.)
    other = ContractSpec('AL2610.SHF', 5., 0.2, 0., 2.)
    with pytest.raises(ValueError, match='margin'):
        account.trade(other, 1, 100.)
    assert account.positions == {'CU2610.SHF': 1}
    assert account.equity == 178.


def test_missing_mark_cannot_drop_a_held_position_from_equity():
    account = FuturesPortfolio(10000.)
    account.trade(spec(), 1, 100.)
    with pytest.raises(ValueError, match='mark'):
        account.mark({}, {'CU2610.SHF': spec()})


def test_fractional_contract_sizing_and_fee_pnl_identity():
    account = FuturesPortfolio(1000.)
    targets = account.target_lots({'CU2610.SHF': 1.}, {'CU2610.SHF': 101.},
                                  {'CU2610.SHF': spec()})
    assert targets == {'CU2610.SHF': 1}
    account.trade(spec(), 1, 101.)
    account.mark({'CU2610.SHF': 99.}, {'CU2610.SHF': spec()})
    assert account.equity == account.initial_equity + account.gross_pnl - account.fees
