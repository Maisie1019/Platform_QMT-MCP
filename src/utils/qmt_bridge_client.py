"""Reuse the research workspace's full-QMT mailbox without an external SDK."""

import importlib
import sys
from pathlib import Path

from ..config import config


class QMTBridgeMarket:
    def __init__(self):
        self._module = None

    def client(self):
        root = Path(config.workspace.root).resolve()
        expected = root / '_framework/qmt/connection.py'
        if not expected.is_file():
            raise FileNotFoundError('Full QMT bridge module missing: ' + str(expected))
        if self._module is None:
            sys.path.insert(0, str(root))
            try:
                module = importlib.import_module('_framework.qmt.connection')
            finally:
                sys.path.remove(str(root))
            if Path(module.__file__).resolve() != expected.resolve():
                raise ImportError('A different _framework.qmt module is already loaded')
            self._module = module
        settings = self._module.read_config()
        if Path(settings['workspace']).resolve() != root:
            raise ValueError('MCP workspace and full-QMT bridge workspace must match')
        return self._module.BridgeClient(settings)

    def status(self):
        client = self.client()
        return {**client.health(), 'symbols': client.config['symbols'],
                'bootstrap': str(Path(config.workspace.root) / '_framework/qmt/qmt_bootstrap.py')}

    def _validate_symbol(self, client, symbol):
        if symbol not in client.config['symbols']:
            raise ValueError('Symbol is outside _framework/configs/qmt.json symbols: ' + symbol)

    def history(self, symbol, start, end, download, dividend_type):
        if dividend_type != 'none':
            raise ValueError('The full-QMT bridge currently supports dividend_type=none only')
        client = self.client()
        self._validate_symbol(client, symbol)
        return client.history([symbol], start, end, download)[symbol].drop(columns=['symbol'], errors='ignore')

    def quote(self, symbol):
        client = self.client()
        self._validate_symbol(client, symbol)
        return client.quotes([symbol]).get(symbol)
