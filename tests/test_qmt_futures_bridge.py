"""The new QMT model can verify futures capabilities but cannot dispatch orders."""

import ast
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest


def load_bridge():
    source = Path(__file__).resolve().parents[1] / 'qmt/futures_bridge.py'
    namespace = {'__file__': str(source)}
    exec(compile(source.read_text(encoding='utf-8-sig'), str(source), 'exec'), namespace)
    namespace['CONFIG'] = json.loads(source.with_name('futures.example.json').read_text(encoding='utf-8'))
    return namespace


def test_python36_syntax_and_dispatch_block():
    source = Path(__file__).resolve().parents[1] / 'qmt/futures_bridge.py'
    ast.parse(source.read_text(encoding='utf-8-sig'), feature_version=(3, 6))
    bridge = load_bridge()
    for action in ('submit', 'futures_submit'):
        with pytest.raises(ValueError, match='dispatch disabled'):
            bridge['process_request']({'action': action}, None)


def test_future_snapshot_cannot_accept_stock_account():
    bridge = load_bridge()
    bridge['_selected_account'] = lambda: 'SIM'
    bridge['get_trade_detail_data'] = lambda *args: [SimpleNamespace(m_nBrokerType=2)]
    with pytest.raises(ValueError, match='futures broker account'):
        bridge['_snapshot']()


def test_future_probe_separates_quotes_and_account_permissions():
    bridge = load_bridge()
    bridge['_selected_account'] = lambda: ''
    context = SimpleNamespace(get_full_tick=lambda symbols: {symbol: {'lastPrice': 100.} for symbol in symbols},
                              get_instrument_detail=lambda symbol: {'VolumeMultiple': 10, 'PriceTick': 1.})
    request = {'id': 'probe_test', 'expires': time.time() + 30, 'action': 'futures_probe',
               'symbols': ['m2701.DF']}
    result = bridge['process_request'](request, context)['data']
    assert result['quotes']['m2701.DF']['lastPrice'] == 100.
    assert result['future_account_verified'] is False
    assert result['dispatch_enabled'] is False


def test_null_instrument_record_is_reported_without_hiding_account_result():
    bridge = load_bridge()
    bridge['_snapshot'] = lambda: {'assets': [{'m_nBrokerType': 1}]}
    context = SimpleNamespace(get_full_tick=lambda symbols: {},
                              get_instrument_detail=lambda symbol: {
                                  'InstrumentID': None, 'VolumeMultiple': None, 'PriceTick': None})
    request = {'id': 'probe_null', 'expires': time.time() + 30, 'action': 'futures_probe',
               'symbols': ['m2701.DF']}
    result = bridge['process_request'](request, context)['data']
    assert result['instruments_verified'] is False
    assert 'm2701.DF' in result['instrument_errors']
    assert result['quotes_available'] is False
    assert result['future_account_verified'] is True


def test_valid_instrument_requires_exact_identity_and_positive_specification():
    bridge = load_bridge()
    context = SimpleNamespace(get_instrument_detail=lambda symbol: {
        'InstrumentID': 'rb2701', 'ExchangeID': 'SF', 'VolumeMultiple': 10, 'PriceTick': 1})
    with pytest.raises(ValueError, match='identity'):
        bridge['_validate_instrument']('m2701.DF', bridge['_instrument_detail'](context, 'm2701.DF'))


def test_readonly_metadata_keeps_actual_exchange_fields_for_diagnosis():
    bridge = load_bridge()
    context = SimpleNamespace(get_full_tick=lambda symbols: {},
                              get_instrument_detail=lambda symbol: {
                                  'InstrumentID': 'm2601', 'ExchangeID': 'DCE',
                                  'VolumeMultiple': 10, 'PriceTick': 1})
    request = {'id': 'probe_raw', 'expires': time.time() + 30, 'action': 'futures_probe',
               'symbols': ['m2701.DF']}
    result = bridge['process_request'](request, context)['data']
    assert result['details']['m2701.DF']['ExchangeID'] == 'DCE'
    assert result['instruments_verified'] is False


@pytest.mark.parametrize('timestamp', [1761548627000, None, float('nan'), True])
def test_missing_or_stale_quote_time_never_passes_current_market_check(timestamp):
    bridge = load_bridge()
    context = SimpleNamespace(get_full_tick=lambda symbols: {
        'm2701.DF': {'lastPrice': 3133., 'time': timestamp}},
        get_instrument_detail=lambda symbol: {})
    request = {'id': 'probe_stale', 'expires': time.time() + 30, 'action': 'futures_probe',
               'symbols': ['m2701.DF']}
    result = bridge['process_request'](request, context)['data']
    assert result['quotes_available'] is True
    assert result['fresh_quotes_verified'] is False


def test_discovery_reports_real_monthly_contracts_without_changing_allowlist():
    bridge = load_bridge()
    sectors = {'大商所': ['m00.DF', 'm2701.DF', 'm2701-P-3000.DF', 'a2701.DF'],
               '上期所': ['rb00.SF', 'rb2701.SF']}
    context = SimpleNamespace(get_stock_list_in_sector=lambda sector: sectors[sector],
                              get_main_contract=lambda symbol: 'm2701' if symbol == 'm00.DF' else 'rb2701')
    original = bridge['CONFIG']['symbols'][:]
    result = bridge['_discover_contracts'](context)
    assert result['大商所']['product_contracts'] == ['m2701.DF']
    assert result['上期所']['product_contracts'] == ['rb2701.SF']
    assert bridge['CONFIG']['symbols'] == original


@pytest.mark.parametrize('symbol,exchange', [('rb2701.SF', 'SHFE'), ('m2701.DF', 'DCE'),
                                             ('TA701.ZF', 'CZCE'), ('sc2612.INE', 'INE'),
                                             ('lc2611.GF', 'GFEX')])
def test_official_exchange_names_resolve_to_qmt_market_codes(symbol, exchange):
    bridge = load_bridge()
    detail = {'InstrumentID': symbol.split('.')[0], 'ExchangeID': exchange,
              'VolumeMultiple': 10, 'PriceTick': 1}
    assert bridge['_validate_instrument'](symbol, detail) == detail


def test_same_contract_number_in_another_exchange_is_not_an_identity_match():
    bridge = load_bridge()
    detail = {'InstrumentID': 'rb2701', 'ExchangeID': 'DCE', 'VolumeMultiple': 10, 'PriceTick': 1}
    with pytest.raises(ValueError, match='identity'):
        bridge['_validate_instrument']('rb2701.SF', detail)


def test_month_series_inspection_keeps_raw_evidence_without_approving_a_contract():
    bridge = load_bridge()
    context = SimpleNamespace(get_full_tick=lambda symbols: {
        'ag01.SF': {'lastPrice': 22000., 'time': int(time.time() * 1000) - 1000}},
        get_instrument_detail=lambda symbol: {
            'InstrumentID': 'ag01', 'InstrumentName': 'ag2601', 'ExchangeID': 'SHFE',
            'VolumeMultiple': 15, 'PriceTick': 1})
    request = {'id': 'inspect_series', 'expires': time.time() + 30, 'action': 'futures_inspect',
               'symbols': ['ag01.SF']}
    result = bridge['process_request'](request, context)['data']
    assert result['details']['ag01.SF']['InstrumentName'] == 'ag2601'
    assert result['fresh_quotes_verified'] is True
    assert result['instruments_verified'] is False
    assert result['dispatch_enabled'] is False
    request['action'] = 'futures_probe'
    with pytest.raises(ValueError, match='allowlist'):
        bridge['process_request'](request, context)


@pytest.mark.parametrize('symbols', [['../ag01.SF'], ['510300.SH'], ['ag01.SF'] * 13])
def test_readonly_inspection_is_bounded_to_futures_codes(symbols):
    bridge = load_bridge()
    request = {'id': 'inspect_bad', 'expires': time.time() + 30, 'action': 'futures_inspect',
               'symbols': symbols}
    with pytest.raises(ValueError):
        bridge['process_request'](request, None)
