"""Small counterexamples for QIS timing and roll allocation, without market APIs."""

import pandas as pd
import pytest

from src.futures.qis import QisAdapter, ResearchDataset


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


def test_historical_cutoff_excludes_future_signals_prices_and_parity_rows(tmp_path, monkeypatch):
    days = pd.to_datetime(['2025-10-24', '2025-10-27', '2025-10-28'])
    processed = tmp_path / 'data/processed/v6'
    processed.mkdir(parents=True)
    raw = tmp_path / 'data/raw'
    raw.mkdir()
    (raw / 'fut_daily_AU.parquet').touch()
    configs = tmp_path / 'configs'
    configs.mkdir()
    (configs / 'index_config.py').write_text('VALUE_MULTIPLIER_SCALE: dict = {}', encoding='utf-8')
    pd.DataFrame({'ret': [0., .1, 100.]}, index=days).to_csv(processed / 'index_level.csv')
    positions = pd.DataFrame([
        dict(trade_date=day, variety='AU', contract1='AU2512.SHF', contract2=None,
             phi1=1., phi2=0., weight=1.) for day in days])
    market = pd.DataFrame(dict(ts_code=['AU2512.SHF'] * 3, trade_date=days,
                               open=[100., 101., 99999.], close=[100., 110., 99999.],
                               pre_close=[99., 100., 110.], settle=[100., 110., 99999.],
                               vol=[1000.] * 3))
    contracts = pd.DataFrame([dict(ts_code='AU2512.SHF', variety='AU', multiplier=10.,
                                   list_date='2024-01-01', delist_date='2025-12-15')])

    def read_parquet(path, **kwargs):
        if path.name == 'daily_positions.parquet':
            return positions.copy(deep=True)
        if path.name == 'contracts.parquet':
            return contracts.copy(deep=True)
        return market.copy(deep=True)

    monkeypatch.setattr(pd, 'read_parquet', read_parquet)
    dataset = ResearchDataset(tmp_path, end_date='2025-10-27')
    assert dataset.parity()['passed'] is True
    assert dataset.parity()['compared'] == 1
    assert dataset.market['trade_date'].max() == days[1]
    original = dataset.adapter.target_frame()
    positions.loc[2, 'weight'] = float('nan')
    market.loc[2, 'close'] = -1.
    changed = ResearchDataset(tmp_path, end_date='2025-10-27')
    pd.testing.assert_frame_equal(original, changed.adapter.target_frame())
    assert changed.parity() == dataset.parity()
    with pytest.raises(ValueError, match='exact-date'):
        changed.adapter.targets('2025-10-28')
    with pytest.raises(ValueError, match='base date'):
        ResearchDataset(tmp_path, end_date='2025-10-24')
