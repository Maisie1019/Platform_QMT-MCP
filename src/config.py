"""Local JSON configuration with environment overrides, independent of cwd."""

import json
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class ServerConfig:
    host: str = '127.0.0.1'
    port: int = 8000
    transport: str = 'stdio'


@dataclass
class StrategyConfig:
    default_symbol: str = '000001.SZ'
    default_start_date: str = '20240101'
    default_end_date: str = '20241231'
    default_short_period: int = 5
    default_long_period: int = 20


@dataclass
class ScreeningConfig:
    default_stock_list: list = field(default_factory=list)


@dataclass
class MarketConfig:
    backend: str = 'xtquant'


@dataclass
class TradingConfig:
    mode: str = 'paper'
    qmt_path: str = ''
    session_id: int = 0
    account_id: str = ''
    simulation_confirmed: bool = False
    max_order_value: float = 100000.0
    max_position_value: float = 500000.0
    min_order_quantity: int = 100
    default_strategy_name: str = 'QuantMCP'
    default_remark: str = 'MCP_Order'


@dataclass
class WorkspaceConfig:
    root: str = 'E:/quantcode'
    data_dir: str = '_framework/data/external/qmt'
    processed_dir: str = '_framework/data/processed/qmt'
    results_dir: str = '_framework/backtests/results/qmt'
    strategy_dir: str = '_framework/strategies/qmt'


@dataclass
class PaperConfig:
    initial_cash: float = 1000000.0
    commission_rate: float = 0.0003
    min_commission: float = 5.0
    sell_tax_rate: float = 0.0005
    quote_max_age_seconds: int = 30
    database: str = '_framework/backtests/results/qmt/paper/account.sqlite3'
    t0_symbols: list = field(default_factory=list)


class Config:
    def __init__(self, config_path=None):
        data = {}
        paths = [Path(config_path or PROJECT_ROOT / 'config.json')]
        if config_path is not None and not paths[0].is_file():
            raise FileNotFoundError(str(paths[0]))
        if config_path is None:
            paths.append(Path(os.environ.get('QUANTMCP_CONFIG', PROJECT_ROOT / 'config.local.json')))
            if 'QUANTMCP_CONFIG' in os.environ and not paths[-1].is_file():
                raise FileNotFoundError(str(paths[-1]))
        for path in paths:
            if path.is_file():
                for section, values in json.loads(path.read_text(encoding='utf-8-sig')).items():
                    if isinstance(values, dict):
                        data.setdefault(section, {}).update(values)
        for section, schema in [('server', ServerConfig), ('strategy', StrategyConfig),
                                ('screening', ScreeningConfig), ('trading', TradingConfig),
                                ('workspace', WorkspaceConfig), ('paper', PaperConfig),
                                ('market', MarketConfig)]:
            names = {item.name for item in fields(schema)}
            setattr(self, section, schema(**{key: value for key, value in data.get(section, {}).items() if key in names}))
        overrides = {
            'QUANTMCP_HOST': ('server', 'host', str),
            'QUANTMCP_PORT': ('server', 'port', int),
            'QUANTMCP_TRANSPORT': ('server', 'transport', str),
            'QMT_PATH': ('trading', 'qmt_path', str),
            'QMT_SESSION_ID': ('trading', 'session_id', int),
            'QMT_ACCOUNT_ID': ('trading', 'account_id', str),
            'QMT_SIMULATION_CONFIRMED': ('trading', 'simulation_confirmed', lambda value: value.lower() == 'true'),
            'QUANTMCP_TRADING_MODE': ('trading', 'mode', str),
            'QUANT_WORKSPACE': ('workspace', 'root', str),
            'QUANTMCP_MARKET_BACKEND': ('market', 'backend', str),
            'MAX_ORDER_VALUE': ('trading', 'max_order_value', float),
            'MAX_POSITION_VALUE': ('trading', 'max_position_value', float),
        }
        for name, (section, key, convert) in overrides.items():
            if name in os.environ:
                setattr(getattr(self, section), key, convert(os.environ[name]))
        if self.trading.mode not in ('paper', 'qmt_simulation'):
            raise ValueError('Trading mode must be paper or qmt_simulation; live trading is disabled')
        if self.market.backend not in ('xtquant', 'qmt_bridge'):
            raise ValueError('Market backend must be xtquant or qmt_bridge')
        if self.server.transport not in ('stdio', 'sse', 'http'):
            raise ValueError('Unsupported MCP transport')
        if not Path(self.workspace.root).is_absolute():
            raise ValueError('Workspace root must be absolute')
        if type(self.trading.min_order_quantity) is not int or self.trading.min_order_quantity < 1:
            raise ValueError('Order lot must be positive')
        for value in (self.paper.initial_cash, self.trading.max_order_value, self.trading.max_position_value):
            if not 0 < float(value) < float('inf'):
                raise ValueError('Cash and risk limits must be finite and positive')
        for value in (self.paper.commission_rate, self.paper.min_commission, self.paper.sell_tax_rate):
            if not 0 <= float(value) < float('inf'):
                raise ValueError('Fees must be finite and nonnegative')
        if not 0 < float(self.paper.quote_max_age_seconds) < float('inf'):
            raise ValueError('Quote freshness must be positive')

    @classmethod
    def from_file(cls, config_path):
        return cls(config_path)


config = Config()
