"""Save reviewed strategy files in the research workspace without executing them."""

import ast
import re
from datetime import datetime

from ..config import config
from ..workspace import workspace_path


class QMTStrategyTool:
    def __init__(self, strategy_dir=None):
        self.strategy_dir = strategy_dir or config.workspace.strategy_dir

    def save_strategy(self, strategy_name, code):
        if not re.fullmatch(r'[\w-]{1,100}(?:\.py)?', strategy_name):
            raise ValueError('Use a simple strategy name without directory separators')
        ast.parse(code)
        filename = strategy_name if strategy_name.endswith('.py') else strategy_name + '.py'
        path = workspace_path(self.strategy_dir) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x', encoding='utf-8') as stream:
            stream.write(code)
        return {'path': str(path), 'status': 'SAVED', 'note': 'Saved only; no execution or automatic registration in QMT'}

    def generate_ma_strategy(self, symbol='000001.SZ', short_period=5, long_period=20, strategy_name=None):
        if not re.fullmatch(r'\d{6}\.(SZ|SH|BJ)', symbol) or not 0 < short_period < long_period:
            raise ValueError('Use a valid symbol and 0 < short_period < long_period')
        name = strategy_name or f'ma_{short_period}_{long_period}_{datetime.now():%Y%m%d_%H%M%S}'
        code = f'''import pandas as pd


def generate_weights(prices: pd.DataFrame) -> pd.DataFrame:
    close = prices[{symbol!r}]
    signal = close.rolling({short_period}).mean() > close.rolling({long_period}).mean()
    return signal.astype(float).to_frame({symbol!r})
'''
        return self.save_strategy(name, code)
