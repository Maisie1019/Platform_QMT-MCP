"""Transactional paper ledger; fills require current QMT quotes."""

import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import config
from .workspace import workspace_path


def validate_order(symbol, quantity, price, direction):
    if not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)', symbol):
        raise ValueError('Use a six-digit cash security symbol with .SH/.SZ/.BJ')
    stock = (symbol.endswith('.SH') and symbol.startswith(('600', '601', '603', '605', '688', '689'))
             or symbol.endswith('.SZ') and symbol.startswith(('000', '001', '002', '003', '300', '301'))
             or symbol.endswith('.BJ') and symbol.startswith(('4', '8', '920')))
    fund = (symbol.endswith('.SH') and symbol.startswith(('50', '51', '52', '56', '58'))
            or symbol.endswith('.SZ') and symbol.startswith(('15', '16')))
    if not stock and not fund:
        raise ValueError('Order routing supports only RMB A-shares and exchange-traded funds, not bonds, indices or derivatives')
    if type(quantity) is not int or quantity <= 0 or quantity % config.trading.min_order_quantity:
        raise ValueError('Quantity must be a positive multiple of the configured lot')
    if direction == 'BUY' and symbol.startswith(('688', '689')) and quantity < 200:
        raise ValueError('STAR-market buys require at least 200 shares')
    if not math.isfinite(price) or price <= 0:
        raise ValueError('Limit price must be finite and positive')
    if direction not in ('BUY', 'SELL'):
        raise ValueError('Direction must be BUY or SELL')
    if quantity * price > config.trading.max_order_value:
        raise ValueError('Single-order value exceeds the risk limit')


class PaperBroker:
    def __init__(self, quote_provider, clock=None):
        self.quote_provider = quote_provider
        self.clock = clock or (lambda: datetime.now(ZoneInfo('Asia/Shanghai')))

    @contextmanager
    def transaction(self):
        path = workspace_path(config.paper.database)
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS lots (id INTEGER PRIMARY KEY, symbol TEXT, quantity INTEGER, unit_cost REAL, trade_date TEXT);
                CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, symbol TEXT, direction TEXT, quantity INTEGER,
                    limit_price REAL, status TEXT, created_at TEXT, fill_price REAL, fee REAL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS consumed_quotes (symbol TEXT, quote_time TEXT, direction TEXT, quantity INTEGER,
                    PRIMARY KEY(symbol,quote_time,direction));
            ''')
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('INSERT OR IGNORE INTO account VALUES (1, ?)', (config.paper.initial_cash,))
            today = self.clock().date().isoformat()
            connection.execute("UPDATE orders SET status='EXPIRED' WHERE status='PENDING' AND substr(created_at,1,10) < ?", (today,))
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def fee(self, symbol, direction, value):
        commission = max(config.paper.min_commission, value * config.paper.commission_rate)
        equity = symbol[0] in '036' or symbol.endswith('.BJ')
        return commission + (value * config.paper.sell_tax_rate if direction == 'SELL' and equity else 0)

    def fresh_quote(self, symbol):
        quote = self.quote_provider(symbol)
        timestamp = datetime.fromisoformat(quote['time'])
        if timestamp.tzinfo is None:
            raise ValueError('Quote timestamp must include timezone')
        age = (self.clock() - timestamp).total_seconds()
        if age < -5 or age > config.paper.quote_max_age_seconds:
            raise ValueError('Quote is stale; paper fills require fresh QMT quotes during the session')
        local = self.clock().astimezone(ZoneInfo('Asia/Shanghai'))
        minute = local.hour * 60 + local.minute
        if local.weekday() >= 5 or not (570 <= minute < 690 or 780 <= minute < 897):
            raise ValueError('Paper matching is limited to continuous stock-market trading hours')
        return quote

    def available_cash(self, connection):
        cash = connection.execute('SELECT cash FROM account WHERE id=1').fetchone()[0]
        for order in connection.execute("SELECT * FROM orders WHERE direction='BUY' AND status='PENDING'"):
            value = order['quantity'] * order['limit_price']
            cash -= value + self.fee(order['symbol'], 'BUY', value)
        return cash

    def sellable(self, connection, symbol):
        today = self.clock().date().isoformat()
        rows = connection.execute('SELECT * FROM lots WHERE symbol=? AND quantity>0', (symbol,))
        return sum(row['quantity'] for row in rows if row['trade_date'] < today or symbol in config.paper.t0_symbols)

    def place_order(self, symbol, quantity, price, direction='BUY'):
        validate_order(symbol, quantity, price, direction)
        quote = self.fresh_quote(symbol)
        with self.transaction() as connection:
            if direction == 'BUY':
                value = quantity * price
                if value + self.fee(symbol, direction, value) > self.available_cash(connection) + 1e-8:
                    raise ValueError('Insufficient unreserved paper cash')
                held = connection.execute('SELECT COALESCE(SUM(quantity),0) FROM lots WHERE symbol=?', (symbol,)).fetchone()[0]
                mark = max(price, quote.get('last', 0), quote.get('ask', 0))
                pending = connection.execute("SELECT quantity,limit_price FROM orders WHERE symbol=? AND direction='BUY' AND status='PENDING'", (symbol,)).fetchall()
                pending_value = sum(row['quantity'] * max(mark, row['limit_price']) for row in pending)
                if not math.isfinite(mark) or (held + quantity) * mark + pending_value > config.trading.max_position_value:
                    raise ValueError('Position value exceeds the risk limit')
            else:
                reserved = connection.execute("SELECT COALESCE(SUM(quantity),0) FROM orders WHERE symbol=? AND direction='SELL' AND status='PENDING'", (symbol,)).fetchone()[0]
                if quantity > self.sellable(connection, symbol) - reserved:
                    raise ValueError('Insufficient sellable paper shares; equity T+1 and pending orders apply')
            order_id = 'PAPER_' + uuid.uuid4().hex
            connection.execute('INSERT INTO orders (id,symbol,direction,quantity,limit_price,status,created_at) VALUES (?,?,?,?,?,?,?)',
                               (order_id, symbol, direction, quantity, price, 'PENDING', self.clock().isoformat()))
            self.fill(connection, order_id, quote)
            return dict(connection.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone())

    def fill(self, connection, order_id, quote):
        order = connection.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        buy = order['direction'] == 'BUY'
        price = quote['ask' if buy else 'bid']
        volume = quote['ask_volume' if buy else 'bid_volume']
        if not math.isfinite(price) or price <= 0 or volume <= 0:
            return
        if (buy and price > order['limit_price']) or (not buy and price < order['limit_price']):
            return
        consumed = connection.execute('SELECT quantity FROM consumed_quotes WHERE symbol=? AND quote_time=? AND direction=?',
                                      (order['symbol'], quote['time'], order['direction'])).fetchone()
        used_volume = consumed[0] if consumed else 0
        if order['quantity'] > volume * 100 - used_volume:
            return
        value = price * order['quantity']
        fee = self.fee(order['symbol'], order['direction'], value)
        if buy:
            connection.execute('UPDATE account SET cash=cash-? WHERE id=1', (value + fee,))
            connection.execute('INSERT INTO lots (symbol,quantity,unit_cost,trade_date) VALUES (?,?,?,?)',
                               (order['symbol'], order['quantity'], (value + fee) / order['quantity'], self.clock().date().isoformat()))
        else:
            if self.sellable(connection, order['symbol']) < order['quantity']:
                raise ValueError('Paper shares are not sellable')
            if value <= fee:
                raise ValueError('Sale proceeds do not cover fees')
            remaining = order['quantity']
            lots = connection.execute('SELECT * FROM lots WHERE symbol=? AND quantity>0 ORDER BY id', (order['symbol'],)).fetchall()
            for lot in lots:
                if lot['trade_date'] == self.clock().date().isoformat() and order['symbol'] not in config.paper.t0_symbols:
                    continue
                used = min(remaining, lot['quantity'])
                connection.execute('UPDATE lots SET quantity=quantity-? WHERE id=?', (used, lot['id']))
                remaining -= used
                if remaining == 0:
                    break
            connection.execute('UPDATE account SET cash=cash+? WHERE id=1', (value - fee,))
        connection.execute("UPDATE orders SET status='FILLED',fill_price=?,fee=? WHERE id=?", (price, fee, order_id))
        connection.execute('INSERT INTO consumed_quotes VALUES (?,?,?,?) ON CONFLICT(symbol,quote_time,direction) DO UPDATE SET quantity=quantity+excluded.quantity',
                           (order['symbol'], quote['time'], order['direction'], order['quantity']))

    def match_pending(self):
        with self.transaction() as connection:
            orders = connection.execute("SELECT * FROM orders WHERE status='PENDING' ORDER BY created_at,id").fetchall()
            results = []
            for order in orders:
                try:
                    quote = self.fresh_quote(order['symbol'])
                    self.fill(connection, order['id'], quote)
                    results.append(dict(connection.execute('SELECT * FROM orders WHERE id=?', (order['id'],)).fetchone()))
                except (ValueError, ConnectionError) as error:
                    results.append({'id': order['id'], 'error': str(error), 'status': 'PENDING'})
            return results

    def cancel_order(self, order_id):
        with self.transaction() as connection:
            changed = connection.execute("UPDATE orders SET status='CANCELLED' WHERE id=? AND status='PENDING'", (order_id,)).rowcount
            if not changed:
                raise ValueError('Only an existing pending paper order can be cancelled')
            return {'id': order_id, 'status': 'CANCELLED'}

    def snapshot(self):
        with self.transaction() as connection:
            positions = []
            for row in connection.execute('SELECT symbol,SUM(quantity) AS quantity,SUM(quantity*unit_cost)/SUM(quantity) AS unit_cost FROM lots WHERE quantity>0 GROUP BY symbol').fetchall():
                positions.append({**dict(row), 'sellable': self.sellable(connection, row['symbol'])})
            return {'mode': 'paper', 'cash': connection.execute('SELECT cash FROM account WHERE id=1').fetchone()[0],
                    'available_cash': self.available_cash(connection), 'positions': positions,
                    'orders': [dict(row) for row in connection.execute('SELECT * FROM orders ORDER BY created_at DESC,id DESC LIMIT 100')],
                    'execution_model': 'manual poll; full fill at current bid/ask when level-one displayed size suffices; DAY orders; no queue or partial fill model'}
