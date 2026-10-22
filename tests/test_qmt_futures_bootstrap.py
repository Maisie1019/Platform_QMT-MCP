"""Regression: explicit QMT callbacks must not share the ETF model globals."""

import ast
import json
from pathlib import Path
from types import SimpleNamespace


def test_bootstrap_registers_explicit_callbacks_and_preserves_runtime_isolation():
    source = Path(__file__).resolve().parents[1] / 'qmt/futures_bootstrap.py'
    text = source.read_text(encoding='utf-8-sig')
    ast.parse(text, feature_version=(3, 6))
    namespace = {'account': 'SIM_TEST', 'get_trade_detail_data': lambda *args: []}
    exec(compile(text, str(source), 'exec'), namespace)
    runtime = namespace['_qis_runtime']
    runtime['_read_config'] = lambda: json.loads(
        source.with_name('futures.example.json').read_text(encoding='utf-8'))
    runtime['_startup'] = lambda *args: None
    timers = []
    context = SimpleNamespace(set_universe=lambda symbols: None,
                              set_account=lambda identity: None,
                              run_time=lambda *args: timers.append(args))
    namespace['init'](context)
    assert timers[0][0] == 'qis_futures_poll'
    assert runtime['account'] == 'SIM_TEST'
    namespace['ROOT'] = 'another_model_root'
    assert runtime['ROOT'].endswith('/logs/qis_bridge')
    assert runtime['CONFIG']['symbols'] == ['m2701.DF', 'rb2701.SF']
