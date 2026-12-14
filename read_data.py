"""Data-only entry point for the project's existing QMT market adapter."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import tempfile
from datetime import date,datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def market_adapter():
    from src.utils.xtquant_client import xt_client
    return xt_client


def check(online=False):
    from src.config import config
    report=dict(status='configured_offline',python=__import__('sys').executable,
                backend=config.market.backend,workspace=config.workspace.root,
                data_only=True,data_query_verified=False,
                adapter_exists=(ROOT/'src/utils/xtquant_client.py').is_file())
    if online:
        adapter=market_adapter()
        connected=bool(adapter.connect())
        report.update(status='connected' if connected else 'connection_unavailable',connected=connected)
    return report


def validate_dates(symbol,start,end):
    if not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)',symbol):raise ValueError('Use a six-digit SH/SZ/BJ security code')
    begin=date.fromisoformat(start);finish=date.fromisoformat(end)
    if begin>finish or (finish-begin).days>366:raise ValueError('Require ascending dates with span at most 366 days')


def history(symbol,start,end,output,adjustment='none'):
    validate_dates(symbol,start,end)
    output=Path(output).resolve();sidecar=output.with_suffix(output.suffix+'.manifest.json')
    if output.suffix.lower()!='.csv':raise ValueError('Output must end with .csv')
    if output.exists() or sidecar.exists():raise FileExistsError('Output or manifest already exists')
    if adjustment not in {'none','front','back','front_ratio','back_ratio'}:raise ValueError('Unknown adjustment')
    adapter=market_adapter()
    frame=adapter.get_market_data(symbol,start,end,False,adjustment)
    import pandas as pd
    frame=frame.copy()
    if len(frame):
        dates=pd.to_datetime(frame.index,errors='coerce')
        if dates.isna().any() or dates.normalize().duplicated().any():raise ValueError('Unparseable or duplicate daily timestamps')
        if ((dates.normalize()<pd.Timestamp(start))|(dates.normalize()>pd.Timestamp(end))).any():raise ValueError('Returned rows outside requested dates')
    frame=frame.rename_axis('date').reset_index()
    report=dict(schema_version=1,provider='qmt',status='ok' if len(frame) else 'empty',
                symbol=symbol,start=start,end=end,frequency='1d',adjustment=adjustment,
                download=False,source=adapter.history_source,rows=len(frame),columns=list(frame.columns),
                retrieved_at=datetime.now(timezone.utc).isoformat(),all_response_rows_exported=True,
                point_in_time_verified=False,full_history_completeness_verified=False,
                output=str(output))
    output.parent.mkdir(parents=True,exist_ok=True)
    staged=[];committed=[]
    try:
        fd,name=tempfile.mkstemp(dir=output.parent,suffix='.csv');os.close(fd)
        csv=Path(name);staged.append(csv);frame.to_csv(csv,index=False,encoding='utf-8-sig')
        report['sha256']=hashlib.sha256(csv.read_bytes()).hexdigest()
        fd,name=tempfile.mkstemp(dir=output.parent,suffix='.json');os.close(fd)
        meta=Path(name);staged.append(meta);meta.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        for src,dst in [(csv,output),(meta,sidecar)]:os.link(src,dst);committed.append(dst)
    except BaseException:
        for path in committed:path.unlink(missing_ok=True)
        raise
    finally:
        for path in staged:path.unlink(missing_ok=True)
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    p=commands.add_parser('check');p.add_argument('--online',action='store_true')
    p=commands.add_parser('history');p.add_argument('--symbol',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True);p.add_argument('--out',required=True);p.add_argument('--adjustment',default='none')
    args=parser.parse_args(argv)
    try:
        if args.command=='check':
            result=check(args.online);code=0 if result['status']!='connection_unavailable' else 2
        else:
            result=history(args.symbol,args.start,args.end,args.out,args.adjustment);code=0 if result['status']=='ok' else 2
    except Exception as exc:
        result=dict(status='failed',error_type=type(exc).__name__,data_only=True);code=1
    print(json.dumps(result,ensure_ascii=False))
    return code


if __name__=='__main__':raise SystemExit(main())
