"""QMT code identities and a separate mailbox over the existing transport."""

import json
import re
from pathlib import Path


class ContractMapper:
    """Map Tushare contract identities using exchange rules, preserving expiry."""

    exchanges = {'SHF': 'SF', 'DCE': 'DF', 'ZCE': 'ZF', 'INE': 'INE', 'GFE': 'GF'}

    @classmethod
    def to_qmt(cls, source):
        match = re.fullmatch(r'([A-Z]+)(\d{3,4})\.(SHF|DCE|ZCE|INE|GFE)', source)
        if not match:
            raise ValueError('only concrete commodity futures contracts are accepted')
        variety, delivery, exchange = match.groups()
        if not 1 <= int(delivery[-2:]) <= 12:
            raise ValueError('invalid delivery month or continuous contract')
        if exchange == 'ZCE':
            delivery = delivery[-3:]
        else:
            if len(delivery) != 4:
                raise ValueError('non-CZCE contracts require YYMM')
            variety = variety.lower()
        return variety + delivery + '.' + cls.exchanges[exchange]


def reconcile_deals(orders, deals):
    """Require account, contract, remark, direction, offset and unique deal ID.

    passorder opType and deal offset enums use DIFFERENT values. Open-long is
    opType=0, while its deal has direction=48 and offset=48.
    """
    rows, identities = [], set()
    for order in orders:
        if type(order['quantity']) is not int or order['quantity'] <= 0:
            raise ValueError('requested quantity must be positive integer lots')
        if type(order['offset']) is not int or order['offset'] not in (0, 1, 2):
            raise ValueError('unsupported long futures operation')
        identity = (order['account'], order['symbol'], order['remark'])
        if not all(isinstance(value, str) and value for value in identity):
            raise ValueError('missing order correlation identity')
        if identity in identities:
            raise ValueError('duplicate order correlation identity')
        identities.add(identity)
        unique = {}
        expected_offset = {0: {48}, 1: {49, 52}, 2: {51}}[order['offset']]
        direction = 48 if order['offset'] == 0 else 49
        for deal in deals:
            symbol = str(deal.get('m_strInstrumentID')) + '.' + str(deal.get('m_strExchangeID'))
            if (symbol != order['symbol'] or deal.get('m_strRemark') != order['remark']
                    or deal.get('m_strAccountID') != order['account']
                    or deal.get('m_nDirection') != direction
                    or deal.get('m_nOffsetFlag') not in expected_offset):
                continue
            identity = deal.get('m_strTradeID')
            if not identity:
                continue
            if type(deal.get('m_nVolume')) is not int or deal['m_nVolume'] <= 0:
                return dict(state='inconsistent', reason='invalid broker deal quantity')
            key = (order['account'], symbol, identity, deal.get('m_strTradeDate'))
            previous = unique.get(key)
            if previous is not None and previous != deal:
                return dict(state='inconsistent', reason='conflicting duplicate deal')
            unique[key] = deal
        quantity = sum(deal['m_nVolume'] for deal in unique.values())
        rows.append(dict(symbol=order['symbol'], requested=order['quantity'], filled=quantity))
    if not rows or any(row['filled'] > row['requested'] or row['filled'] < 0 for row in rows):
        state = 'inconsistent'
    elif all(row['filled'] == row['requested'] for row in rows):
        state = 'filled'
    elif any(row['filled'] for row in rows):
        state = 'partially_filled'
    else:
        state = 'awaiting_deals'
    return dict(state=state, orders=rows)


class QmtFuturesGateway:
    """Reuse BridgeClient transport, with isolated futures config and ledger paths."""

    def __init__(self, project_root=None):
        from ..utils.qmt_bridge_client import QMTBridgeMarket

        self.project = Path(project_root or Path(__file__).resolve().parents[2])
        self.settings = json.loads((self.project / 'qmt/futures.example.json').read_text(encoding='utf-8'))
        local = self.project / 'config.futures.local.json'
        if local.exists():
            self.settings.update(json.loads(local.read_text(encoding='utf-8-sig')))
        self.client = QMTBridgeMarket().client()
        self.client.config = self.settings
        self.client.root = self.project / 'logs/qis_bridge'

    def status(self):
        return self.client.health()

    def probe(self):
        response = self.client.request('futures_probe', symbols=self.settings['symbols'])
        return response['data']

    def inspect_market(self, symbols):
        """Compare GUI series codes and dated contracts without querying accounts."""
        return self.client.request('futures_inspect', symbols=symbols)['data']
