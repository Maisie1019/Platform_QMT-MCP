"""Full-QMT historical backtest example; load inside the QMT model editor."""

import datetime
import math

SYMBOL = '510300.SH'
VIRTUAL_ACCOUNT = 'testS'
SHORT_PERIOD = 5
LONG_PERIOD = 20
ENTRY_QUANTITY = 100


def _require_backtest(context):
    if not getattr(context, 'do_back_test', False):
        raise RuntimeError('Historical Backtest only. Do not use Run or Model Trading for this example.')


def _date(context, position):
    zone = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.fromtimestamp(context.get_bar_timetag(position) / 1000.0, zone).strftime('%Y%m%d')


def _daily_values(frame, field, end):
    if hasattr(frame, 'iterrows'):
        pairs = list(frame[field].items())
    elif isinstance(frame, dict):
        if not frame:
            return []
        if 'stime' not in frame or field not in frame or len(frame['stime']) != len(frame[field]):
            raise ValueError('Missing or misaligned raw QMT columns')
        pairs = list(zip(frame['stime'], frame[field]))
    else:
        pairs = []
        for record in frame:
            if isinstance(record, dict):
                pairs.append((record['stime'], record[field]))
            elif len(record) == 2:
                pairs.append((record[0], record[1]))
            else:
                raise ValueError('Unexpected raw QMT row length')
    values = []
    for label, value in pairs:
        label = str(label)
        if label.isdigit() and len(label) == 13:
            zone = datetime.timezone(datetime.timedelta(hours=8))
            date = datetime.datetime.fromtimestamp(int(label) / 1000.0, zone).strftime('%Y%m%d')
        else:
            date = label.replace('-', '')[:8]
        if len(date) != 8 or not date.isdigit():
            raise ValueError('Unexpected daily bar timestamp from QMT')
        if date <= end:
            price = float(value)
            if not math.isfinite(price) or price <= 0:
                raise ValueError('Invalid historical price from QMT')
            values.append((date, price))
    values.sort()
    if len({date for date, price in values}) != len(values):
        raise ValueError('Duplicate daily bars from QMT')
    return values


def _read_daily(context, field, end, count, start=''):
    getter = getattr(context, 'get_market_data_ex_ori', None)
    if not callable(getter):
        getter = context.get_market_data_ex
    result = getter(
        fields=[field], stock_code=[SYMBOL], period='1d', start_time=start, end_time=end,
        count=count, dividend_type='none', fill_data=False, subscribe=False)
    return _daily_values(result.get(SYMBOL, []), field, end)


def init(ContextInfo):
    _require_backtest(ContextInfo)
    if str(ContextInfo.stockcode) + '.' + str(ContextInfo.market) != SYMBOL:
        raise ValueError('Select 510300.SH as the main chart instrument')
    if str(ContextInfo.period).lower() != '1d':
        raise ValueError('Select daily bars (1d) before backtesting')
    ContextInfo.set_universe([SYMBOL])
    ContextInfo.last_evaluated_bar = -1
    print('Historical MA 5/20 example: testS virtual account, 100-share entries, prior-close signal / next-open execution.')


def handlebar(ContextInfo):
    _require_backtest(ContextInfo)
    position = ContextInfo.barpos
    if position < 1 or position == ContextInfo.last_evaluated_bar:
        return
    ContextInfo.last_evaluated_bar = position
    previous = _date(ContextInfo, position - 1)
    current = _date(ContextInfo, position)
    closes = _read_daily(ContextInfo, 'close', previous, LONG_PERIOD)
    if len(closes) < LONG_PERIOD or closes[-1][0] != previous:
        return
    opens = _read_daily(ContextInfo, 'open', current, 1, current)
    if not opens or opens[-1][0] != current:
        return
    fast = sum(price for date, price in closes[-SHORT_PERIOD:]) / SHORT_PERIOD
    slow = sum(price for date, price in closes[-LONG_PERIOD:]) / LONG_PERIOD
    positions = get_trade_detail_data(VIRTUAL_ACCOUNT, 'STOCK', 'POSITION')
    if positions is None:
        raise RuntimeError('QMT virtual account positions are unavailable')
    holding = next((item for item in positions
                    if item.m_strInstrumentID + '.' + item.m_strExchangeID == SYMBOL), None)
    quantity = 0 if holding is None else int(holding.m_nVolume)
    if fast > slow and quantity == 0:
        order_shares(SYMBOL, ENTRY_QUANTITY, 'FIX', opens[-1][1], ContextInfo, VIRTUAL_ACCOUNT)
    elif fast <= slow and quantity > 0:
        sellable = min(quantity, int(holding.m_nCanUseVolume)) // 100 * 100
        if sellable:
            order_shares(SYMBOL, -sellable, 'FIX', opens[-1][1], ContextInfo, VIRTUAL_ACCOUNT)
