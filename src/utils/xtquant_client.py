"""Lazy XTQuant market connection with protocol-safe diagnostics."""

import contextlib
import sys
from datetime import datetime
from threading import RLock
from zoneinfo import ZoneInfo

import pandas as pd

from ..config import config
from .qmt_bridge_client import QMTBridgeMarket

SDK_LOCK = RLock()


class XTQuantClient:
    def __init__(self):
        self._xt = None
        self._connected = False
        self.last_error = None
        self._subscriptions = {}
        self._bridge = QMTBridgeMarket()

    @property
    def backend(self):
        return config.market.backend

    @property
    def history_source(self):
        return 'QMT.ContextInfo.get_market_data_ex' if self.backend == 'qmt_bridge' else 'QMT.xtdata'

    def bridge_status(self):
        return self._bridge.status() if self.backend == 'qmt_bridge' else None

    def connect(self):
        try:
            if self.backend == 'qmt_bridge':
                self._connected = bool(self._bridge.status().get('ready'))
                if not self._connected:
                    raise ConnectionError('Full QMT bridge is offline; run _framework/qmt/qmt_bootstrap.py in a QMT Python model')
                self.last_error = None
                return True
            if not self._connected:
                self._subscriptions.clear()
            with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
                from xtquant import xtdata
                xtdata.enable_hello = False
                self._xt = xtdata
                client = xtdata.connect()
            self._connected = client is not None and client.is_connected()
            if not self._connected:
                raise ConnectionError('QMT market connection is unavailable')
            self.last_error = None
        except Exception as error:
            self._connected = False
            self.last_error = str(error)
        return self._connected

    def is_connected(self):
        if self.backend == 'qmt_bridge':
            return self.connect()
        if self._connected and self._xt is not None:
            try:
                with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
                    self._connected = self._xt.get_client().is_connected()
            except Exception as error:
                self._connected = False
                self.last_error = str(error)
        return self._connected

    def require_connection(self):
        if not self.is_connected() and not self.connect():
            raise ConnectionError(str(self.last_error))

    def get_market_data(self, symbol, start_date, end_date, download=False, dividend_type='none'):
        self.require_connection()
        start = pd.Timestamp(start_date).strftime('%Y%m%d')
        end = pd.Timestamp(end_date).strftime('%Y%m%d')
        if start > end:
            raise ValueError('Start date must not follow end date')
        if dividend_type not in ('none', 'front', 'back', 'front_ratio', 'back_ratio'):
            raise ValueError('Unsupported dividend adjustment')
        if self.backend == 'qmt_bridge':
            with SDK_LOCK:
                return self._bridge.history(symbol, start, end, download, dividend_type)
        with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
            if download:
                self._xt.download_history_data(symbol, '1d', start, end)
            result = self._xt.get_market_data_ex(
                field_list=['open', 'high', 'low', 'close', 'volume', 'amount'],
                stock_list=[symbol], period='1d', start_time=start, end_time=end,
                dividend_type=dividend_type, fill_data=False)
        frame = result.get(symbol)
        if frame is None or frame.empty:
            raise ValueError('No QMT historical data; request download or check market permissions')
        frame = frame.copy()
        labels = frame.index.astype(str)
        if all(len(label) == 8 and label.isdigit() for label in labels):
            frame.index = pd.to_datetime(labels, format='%Y%m%d')
        elif pd.api.types.is_numeric_dtype(frame.index):
            frame.index = pd.to_datetime(frame.index, unit='ms', utc=True).tz_convert('Asia/Shanghai').tz_localize(None).normalize()
        else:
            frame.index = pd.to_datetime(labels).normalize()
        frame = frame.sort_index()
        if frame.index.has_duplicates:
            raise ValueError('QMT returned duplicate daily bars')
        return frame

    def quote(self, symbol):
        self.require_connection()
        with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
            if self.backend == 'qmt_bridge':
                data = self._bridge.quote(symbol)
            else:
                if symbol not in self._subscriptions:
                    sequence = self._xt.subscribe_quote(symbol, period='tick', count=0)
                    if sequence < 0:
                        raise ConnectionError('QMT tick subscription failed')
                    self._subscriptions[symbol] = sequence
                data = self._xt.get_full_tick([symbol]).get(symbol)
        if not data:
            raise ValueError('QMT has no quote yet; wait for the next subscribed tick and retry: ' + symbol)
        raw_time = data.get('time') or data.get('timetag')
        if raw_time is None:
            raise ValueError('QMT quote has no exchange timestamp')
        if isinstance(raw_time, (int, float)) or (str(raw_time).isdigit() and len(str(raw_time)) == 13):
            timestamp = datetime.fromtimestamp(float(raw_time) / 1000, ZoneInfo('Asia/Shanghai'))
        else:
            label = str(raw_time)
            timestamp = pd.to_datetime(label, format='%Y%m%d%H%M%S' if label.isdigit() and len(label) == 14 else None)
            if pd.isna(timestamp):
                raise ValueError('QMT quote has an invalid timestamp')
            timestamp = timestamp.tz_localize('Asia/Shanghai') if timestamp.tzinfo is None else timestamp.tz_convert('Asia/Shanghai')

        def first_level(key):
            values = data.get(key)
            return values[0] if values is not None and len(values) else 0

        return {
            'symbol': symbol, 'time': timestamp.isoformat(),
            'last': float(data.get('lastPrice', 0)),
            'ask': float(first_level('askPrice')),
            'bid': float(first_level('bidPrice')),
            'ask_volume': int(first_level('askVol')),
            'bid_volume': int(first_level('bidVol')),
            'source': 'QMT.ContextInfo.get_full_tick' if self.backend == 'qmt_bridge' else 'QMT.get_full_tick',
        }

    def get_stock_list(self, sector='沪深A股'):
        self.require_connection()
        if self.backend == 'qmt_bridge':
            raise NotImplementedError('Sector discovery is unavailable through the full-QMT bridge')
        with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
            return self._xt.get_stock_list_in_sector(sector)

    def disconnect(self):
        if self._xt is not None:
            with SDK_LOCK, contextlib.redirect_stdout(sys.stderr):
                self._xt.disconnect()
        self._connected = False
        self._subscriptions.clear()


xt_client = XTQuantClient()
