"""QMT identity mapping and fill evidence must be exact, never inferred by totals."""

import pytest

from src.futures.gateway import ContractMapper, reconcile_deals


@pytest.mark.parametrize('source,expected', [('CU2611.SHF', 'cu2611.SF'),
                                           ('M2701.DCE', 'm2701.DF'),
                                           ('TA701.ZCE', 'TA701.ZF'),
                                           ('TA2701.ZCE', 'TA701.ZF'),
                                           ('SC2612.INE', 'sc2612.INE'),
                                           ('LC2611.GFE', 'lc2611.GF')])
def test_maps_exchange_and_case_without_changing_delivery(source, expected):
    assert ContractMapper.to_qmt(source) == expected


@pytest.mark.parametrize('source', ['CU.SHF', 'CU00.SHF', 'M2701.CFX', '../rb2701.SF'])
def test_continuous_or_unknown_contracts_are_not_tradeable(source):
    with pytest.raises(ValueError):
        ContractMapper.to_qmt(source)


def test_filled_requires_matching_deal_not_dispatch_or_order_status():
    order = {'symbol': 'cu2611.SF', 'quantity': 1, 'remark': 'qis_test_0', 'account': 'SIM', 'offset': 0}
    assert reconcile_deals([order], [])['state'] == 'awaiting_deals'
    deal = {'m_strInstrumentID': 'cu2611', 'm_strExchangeID': 'SF',
            'm_strRemark': 'other_strategy', 'm_nVolume': 1, 'm_strTradeID': 'A',
            'm_strAccountID': 'SIM', 'm_nOffsetFlag': 48, 'm_nDirection': 48}
    assert reconcile_deals([order], [deal])['state'] == 'awaiting_deals'
    deal['m_strRemark'] = 'qis_test_0'
    assert reconcile_deals([order], [deal, deal])['state'] == 'filled'


def test_wrong_account_or_direction_cannot_be_accepted_as_fill():
    order = {'symbol': 'cu2611.SF', 'quantity': 1, 'remark': 'qis_test_0',
             'account': 'SIM', 'offset': 0}
    deal = {'m_strInstrumentID': 'cu2611', 'm_strExchangeID': 'SF',
            'm_strRemark': 'qis_test_0', 'm_nVolume': 1, 'm_strTradeID': 'A',
            'm_strAccountID': 'OTHER', 'm_nOffsetFlag': 0}
    assert reconcile_deals([order], [deal])['state'] != 'filled'


@pytest.mark.parametrize('volume', [1.5, True, -1, 0])
def test_invalid_broker_volume_is_never_rounded_into_a_fill(volume):
    order = {'symbol': 'cu2611.SF', 'quantity': 1, 'remark': 'qis_test_0',
             'account': 'SIM', 'offset': 0}
    deal = {'m_strInstrumentID': 'cu2611', 'm_strExchangeID': 'SF',
            'm_strRemark': 'qis_test_0', 'm_nVolume': volume, 'm_strTradeID': 'A',
            'm_strAccountID': 'SIM', 'm_nOffsetFlag': 48, 'm_nDirection': 48}
    assert reconcile_deals([order], [deal])['state'] == 'inconsistent'


def test_one_deal_cannot_satisfy_two_orders_with_the_same_identity():
    order = {'symbol': 'cu2611.SF', 'quantity': 1, 'remark': 'qis_test_0',
             'account': 'SIM', 'offset': 0}
    with pytest.raises(ValueError, match='duplicate'):
        reconcile_deals([order, order], [])
