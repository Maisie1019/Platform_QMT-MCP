"""Account-level replay invariants and durable paper request semantics."""

import pandas as pd
import pytest

from src.futures.portfolio import ContractSpec
from src.futures.replay import FuturesReplay, PaperLedger


def test_replay_pnl_includes_held_contract_gap_before_roll():
    days = pd.date_range('2026-09-01', periods=3)
    weights = pd.DataFrame({'CU2610.SHF': [1., 0.], 'CU2611.SHF': [0., 1.]}, index=days[1:])
    prices = pd.DataFrame({'CU2610.SHF': [100., 110., 120.],
                           'CU2611.SHF': [200., 200., 200.]}, index=days)
    opens = prices.copy()
    opens.loc[days[1], 'CU2610.SHF'] = 100.
    specs = {symbol: ContractSpec(symbol, 1., .2, 0.) for symbol in prices}
    engine = FuturesReplay(specs, initial_equity=1000., slippage=0.)
    result = engine.run(weights, opens, prices, prices * 0 + 100.)
    assert result['equity'].iloc[-1]['equity'] == pytest.approx(1200.)
    assert result['fills']['quantity'].map(lambda value: int(value) == value).all()


def test_margin_and_slippage_are_not_fabricated_fills():
    days = pd.date_range('2026-09-01', periods=2)
    prices = pd.DataFrame({'CU2610.SHF': [100., 100.]}, index=days)
    weights = pd.DataFrame({'CU2610.SHF': [1.]}, index=days[1:])
    specs = {'CU2610.SHF': ContractSpec('CU2610.SHF', 1., .2, 0.)}
    result = FuturesReplay(specs, 1000., 0.).run(weights, prices, prices, prices * 0)
    assert result['fills'].empty
    assert len(result['rejected']) == 1
    assert result['equity'].iloc[-1]['equity'] == 1000.


def test_paper_restart_idempotency_and_payload_conflict(tmp_path):
    path = tmp_path / 'paper.sqlite'
    first = PaperLedger(path)
    payload = {'trade_date': '2026-09-02', 'targets': {'CU2610.SHF': 1}}
    assert first.record('day1', payload, {'equity': 999.}) == {'equity': 999.}
    restarted = PaperLedger(path)
    assert restarted.record('day1', payload, {'equity': 1.}) == {'equity': 999.}
    with pytest.raises(ValueError, match='different'):
        restarted.record('day1', {'trade_date': '2026-09-03'}, {})
