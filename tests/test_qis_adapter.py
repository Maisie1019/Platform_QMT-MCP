"""Small counterexamples for QIS timing and roll allocation, without market APIs."""

import pandas as pd
import pytest

from src.futures.qis import QisAdapter


def market_fixture():
    days = pd.date_range('2026-09-01', periods=3)
    positions = pd.DataFrame([
        dict(trade_date=day, variety='CU', contract1='CU2610.SHF',
             contract2='CU2611.SHF', phi1=2 / 3, phi2=1 / 3, weight=1.0)
        for day in days[1:]
    ])
    prices = pd.DataFrame({'CU2610.SHF': [100., 110., 120.],
                           'CU2611.SHF': [200., 200., 190.]}, index=days)
    return positions, prices


def test_roll_ratios_are_lots_not_notional_weights():
    positions, prices = market_fixture()
    adapter = QisAdapter(positions, prices)
    targets = adapter.targets('2026-09-02')
    assert targets['CU2610.SHF'] == pytest.approx(0.5)
    assert targets['CU2611.SHF'] == pytest.approx(0.5)
    assert adapter.research_returns().loc['2026-09-02'] == pytest.approx(0.05)


def test_today_price_changes_cannot_change_today_signal():
    positions, prices = market_fixture()
    original = QisAdapter(positions, prices).targets('2026-09-02')
    prices.loc['2026-09-02'] *= 7
    changed = QisAdapter(positions, prices).targets('2026-09-02')
    pd.testing.assert_series_equal(original, changed)


def test_no_forward_fill_of_signal_into_future():
    positions, prices = market_fixture()
    with pytest.raises(ValueError, match='signal'):
        QisAdapter(positions, prices).targets('2026-10-22')


@pytest.mark.parametrize('field,value', [('phi1', -1.), ('phi2', float('nan')),
                                         ('weight', float('inf'))])
def test_invalid_signal_rejected(field, value):
    positions, prices = market_fixture()
    positions.loc[0, field] = value
    with pytest.raises(ValueError):
        QisAdapter(positions, prices)


def test_duplicate_signal_and_missing_reference_price_rejected():
    positions, prices = market_fixture()
    with pytest.raises(ValueError, match='duplicate'):
        QisAdapter(pd.concat([positions, positions.iloc[:1]]), prices)
    prices.loc['2026-09-01', 'CU2610.SHF'] = float('nan')
    with pytest.raises(ValueError, match='reference'):
        QisAdapter(positions, prices).targets('2026-09-02')
