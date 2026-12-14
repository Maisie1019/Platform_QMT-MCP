import hashlib
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

spec=importlib.util.spec_from_file_location('qmt_read_data',Path(__file__).parents[1]/'read_data.py')
tool=importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def test_bad_date_and_overwrite_fail_before_connect(tmp_path,monkeypatch):
    def no_connection():raise AssertionError('must not connect')
    monkeypatch.setattr(tool,'market_adapter',no_connection)
    with pytest.raises(ValueError):tool.history('510300.SH','2026-11-28','2026-11-27',tmp_path/'x.csv')
    path=tmp_path/'existing.csv';path.write_text('original')
    with pytest.raises(FileExistsError):tool.history('510300.SH','2026-11-27','2026-11-27',path)
    assert path.read_text()=='original'


def test_history_reuses_adapter_without_download_and_preserves_zero_volume(tmp_path,monkeypatch):
    class Adapter:
        history_source='existing_qmt_adapter'
        def get_market_data(self,*args):
            assert args==('510300.SH','2026-11-27','2026-11-27',False,'none')
            return pd.DataFrame({'open':[4.0],'high':[4.1],'low':[3.9],'close':[4.0],
                                 'volume':[0.0],'amount':[0.0]},index=pd.to_datetime(['2026-11-27']))
    monkeypatch.setattr(tool,'market_adapter',lambda:Adapter())
    path=tmp_path/'bars.csv';report=tool.history('510300.SH','2026-11-27','2026-11-27',path)
    assert report['rows']==1 and report['status']=='ok'
    assert report['sha256']==hashlib.sha256(path.read_bytes()).hexdigest()
    assert pd.read_csv(path)['volume'].tolist()==[0.]
    assert report['point_in_time_verified'] is False


def test_query_rejects_rows_outside_the_requested_day(tmp_path,monkeypatch):
    class Adapter:
        history_source='test'
        def get_market_data(self,*args):
            return pd.DataFrame({'close':[4.]},index=pd.to_datetime(['2026-11-26']))
    monkeypatch.setattr(tool,'market_adapter',lambda:Adapter())
    with pytest.raises(ValueError,match='outside'):tool.history('510300.SH','2026-11-27','2026-11-27',tmp_path/'bad.csv')
    assert not (tmp_path/'bad.csv').exists()
