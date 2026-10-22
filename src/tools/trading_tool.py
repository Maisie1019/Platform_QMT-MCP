"""Explicit paper and opt-in QMT simulation routing."""

import contextlib
import os
import sys

from ..config import config
from ..paper import PaperBroker, validate_order
from ..utils.xtquant_client import SDK_LOCK, xt_client


class TradingTool:
    def __init__(self):
        self.paper = PaperBroker(xt_client.quote)
        self.trader = None
        self.account = None
        self.constants = None

    def _broker(self):
        with SDK_LOCK:
            return self._connect_broker()

    def _connect_broker(self):
        settings = config.trading
        if config.market.backend == 'qmt_bridge':
            raise ConnectionError('Full QMT broker simulation uses E:/quantcode/_scripts/qmt.ps1 broker; MCP orders must stay in paper mode for this backend')
        if settings.mode != 'qmt_simulation' or settings.simulation_confirmed is not True:
            raise PermissionError('Broker orders require qmt_simulation and simulation_confirmed=true in local configuration')
        if not settings.account_id or not settings.qmt_path or not os.path.isdir(settings.qmt_path):
            raise ValueError('Configure the simulation account ID and actual QMT userdata directory')
        if self.trader is None:
            with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
                from xtquant.xttrader import XtQuantTrader
                from xtquant.xttype import StockAccount
                from xtquant import xtconstant
                trader = XtQuantTrader(settings.qmt_path, settings.session_id or (os.getpid() * 1000 + 17))
                trader.start()
                try:
                    if trader.connect() != 0:
                        raise ConnectionError('QMT simulation trading connection failed; enable MiniQMT and log in')
                    account = StockAccount(settings.account_id)
                    infos = trader.query_account_infos()
                    if not infos or not any(item.account_id == settings.account_id for item in infos):
                        raise ValueError('Configured simulation account is not present in QMT')
                    if trader.subscribe(account) != 0:
                        raise ConnectionError('QMT simulation account subscription failed')
                except Exception:
                    trader.stop()
                    raise
            self.trader, self.account, self.constants = trader, account, xtconstant
        return self.trader, self.account

    def place_order(self, symbol, quantity, price, direction='BUY'):
        validate_order(symbol, quantity, price, direction)
        if config.trading.mode == 'paper':
            return self.paper.place_order(symbol, quantity, price, direction)
        trader, account = self._broker()
        with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
            asset = trader.query_stock_asset(account)
            positions = trader.query_stock_positions(account)
            pending = trader.query_stock_orders(account, cancelable_only=True)
            if asset is None or positions is None or pending is None:
                raise ConnectionError('Cannot verify simulation account cash, positions and pending orders')
            position = next((item for item in positions if item.stock_code == symbol), None)
            if direction == 'BUY':
                held = getattr(position, 'volume', 0)
                mark = max(price, getattr(position, 'market_value', 0) / held if held else price)
                reserved_value = sum(max(0, item.order_volume - item.traded_volume) * max(mark, item.price) for item in pending
                                     if item.stock_code == symbol and item.order_type == self.constants.STOCK_BUY)
                if (held + quantity) * mark + reserved_value > config.trading.max_position_value:
                    raise ValueError('Broker position would exceed the configured limit')
                if quantity * price * (1 + config.paper.commission_rate) + config.paper.min_commission > asset.cash:
                    raise ValueError('Insufficient available simulation account cash')
            elif position is None or position.can_use_volume < quantity:
                raise ValueError('Insufficient sellable simulation account shares')
            order_id = trader.order_stock(account, symbol,
                self.constants.STOCK_BUY if direction == 'BUY' else self.constants.STOCK_SELL,
                quantity, self.constants.FIX_PRICE, price, config.trading.default_strategy_name,
                config.trading.default_remark)
        if order_id <= 0:
            raise RuntimeError(f'QMT rejected submission: {order_id}')
        return {'mode': 'qmt_simulation', 'order_id': str(order_id), 'status': 'SUBMITTED',
                'note': 'Submission acknowledgement only; query account for execution status'}

    def cancel_order(self, order_id):
        if config.trading.mode == 'paper':
            return self.paper.cancel_order(order_id)
        trader, account = self._broker()
        with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
            result = trader.cancel_order_stock(account, int(order_id))
        if result != 0:
            raise RuntimeError(f'QMT cancel request failed: {result}')
        return {'order_id': order_id, 'status': 'CANCEL_REQUESTED', 'mode': 'qmt_simulation'}

    def snapshot(self):
        if config.trading.mode == 'paper':
            return self.paper.snapshot()
        trader, account = self._broker()
        with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
            asset = trader.query_stock_asset(account)
            positions = trader.query_stock_positions(account)
            orders = trader.query_stock_orders(account)
        if asset is None or positions is None or orders is None:
            raise ConnectionError('Simulation account query failed')
        return {'mode': 'qmt_simulation', 'cash': asset.cash, 'total_asset': asset.total_asset,
                'positions': [{'symbol': item.stock_code, 'quantity': item.volume, 'sellable': item.can_use_volume}
                              for item in positions],
                'orders': [{'order_id': str(item.order_id), 'symbol': item.stock_code, 'status': item.order_status,
                            'quantity': item.order_volume, 'filled': item.traded_volume} for item in orders[-100:]]}

    def close(self):
        if self.trader is not None:
            with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
                self.trader.stop()
            self.trader = None
