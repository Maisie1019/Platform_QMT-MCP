"""python -m _framework.qmt.cli --help; normally use _scripts/qmt.ps1."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import re
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from .broker_validation import reconcile_orders, validation_order
from .connection import (
    WORKSPACE,
    BridgeClient,
    atomic_json,
    data_client,
    import_history,
    runtime_dir,
    save_history,
)
from .engine import Portfolio, plan_orders, replay
from .market import close_matrix, completed_weights, normalize_bars
from .provenance import file_hash, run_identity
from .storage import PaperStore


def now():
    return pd.Timestamp.now(tz="Asia/Shanghai")


def strategy(config):
    module, name = config["strategy_factory"].split(":")
    return getattr(importlib.import_module(module), name)(config)


def costs(config):
    return {
        key: config[key] for key in ("commission", "min_commission", "slippage", "max_order_value")
    }


def clean_json(value):
    if isinstance(value, dict):
        return {k: clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    return value


def show(value):
    print(json.dumps(clean_json(value), ensure_ascii=False, indent=2, default=str))


def save_result(config, result, manifest, identity=None):
    from _framework.utils.performance import performance_summary

    identity = identity or run_identity(config, strategy(config), manifest)
    frozen_files = {**identity["code_sha256"], **identity.get("model_artifacts", {})}
    if any(file_hash(path) != digest for path, digest in frozen_files.items()):
        raise ValueError("Code changed during the run; rerun from a frozen source version")

    folder = (
        WORKSPACE
        / "_framework/backtests/results/qmt"
        / (now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6])
    )
    folder.mkdir(parents=True)
    for key, frame in result.items():
        frame.to_csv(folder / (key + ".csv"), encoding="utf-8-sig", index=key == "equity")
    returns = result["equity"]["returns"]
    metrics = performance_summary(returns)
    equity = result["equity"]["equity"]
    # Include initial capital in the running peak, even if the first trade loses money.
    metrics["max_drawdown"] = float((equity / equity.cummax() - 1).min())
    fills = result["fills"]
    metrics["total_fees"] = float(fills["fee"].sum()) if len(fills) else 0.0
    metrics["slippage_cost"] = float(fills["slippage_cost"].sum()) if len(fills) else 0.0
    metrics["one_way_turnover"] = (
        float((fills["quantity"] * fills["price"]).sum() / equity.mean()) if len(fills) else 0.0
    )
    summary = {
        "source": manifest,
        "strategy": config["strategy_factory"],
        "config": {
            k: config[k]
            for k in ["name", "symbols", "initial_cash", "commission", "min_commission", "slippage"]
        },
        "metrics": clean_json(metrics),
        "execution": "previous completed daily signal -> next open reference; cash/lot/T+1 and volume caps; separate cost debits",
        "limitations": "Corporate actions require verified source events; daily volume does not prove opening liquidity; no queue model or profitability claim.",
        "execution_contract": {
            "history": "session_open_reference",
            "online": config.get("execution_policy", "current_quote"),
            "actual_window_verified": False,
        },
        "run_identity": identity["identity"],
    }
    atomic_json(folder / "summary.json", summary)
    lines = [
        "# QMT ETF 回测",
        "",
        f"数据来源：{manifest['source']}",
        "",
        "信号使用此前完整日线，次日开盘参考价限量模拟；手续费与滑点分别扣除，计入现金、整手与T+1。",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
    ]
    lines += [f"| {key} | {value:.6f} |" for key, value in metrics.items() if math.isfinite(value)]
    lines += [
        "",
        "原始现金价格用于成交/估值；公司行为仅按已复核事件处理，未复核则准入阻断；日线容量上限不证明开盘盘口可成交。",
        "示例用于连通性验证，不作策略有效性结论。",
        "",
        "明细：equity.csv / signals.csv / fills.csv / rejected.csv / summary.json。",
    ]
    (folder / "report.md").write_text("\n".join(lines), encoding="utf-8")
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(10, 6))
    (equity / config["initial_cash"]).plot(ax=axes[0], title="Equity / initial capital")
    (equity / equity.cummax() - 1).plot(ax=axes[1], title="Drawdown")
    fig.suptitle(manifest["source"])
    fig.tight_layout()
    fig.savefig(folder / "equity.png", dpi=130)
    plt.close(fig)
    identity["artifacts"] = {p.name: file_hash(p) for p in folder.iterdir() if p.is_file()}
    atomic_json(folder / "manifest.json", identity)
    return folder, metrics


def demo(config):
    rng = np.random.default_rng(42)
    dates = pd.bdate_range("2024-01-02", periods=180)
    bars = {}
    for number, symbol in enumerate(config["symbols"]):
        close = (3 + number) * np.exp(np.cumsum(rng.normal(0.0002, 0.008, len(dates))))
        opens = np.r_[close[0], close[:-1]] * np.exp(rng.normal(0, 0.002, len(dates)))
        bars[symbol] = normalize_bars(
            pd.DataFrame(
                {
                    "date": dates,
                    "open": opens,
                    "close": close,
                    "high": np.maximum(opens, close) * 1.003,
                    "low": np.minimum(opens, close) * 0.997,
                    "volume": 1000000,
                    "amount": close * 100000000,
                }
            ),
            symbol,
        )
    result = replay(
        bars,
        strategy(config),
        initial_cash=config["initial_cash"],
        max_participation=config.get("max_participation", 0.1),
        volume_multiplier=config.get("volume_multiplier", 100),
        **costs(config),
    )
    folder, metrics = save_result(
        config, result, {"source": "SYNTHETIC_OFFLINE_DEMO", "seed": 42, "rows": len(dates)}
    )
    show(
        {"message": "合成数据离线验证；不是 QMT 实际行情结果", "output": folder, "metrics": metrics}
    )


def doctor(config):
    import importlib.metadata

    health = BridgeClient(config).health()
    report = {
        "time": now().isoformat(),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "workspace": str(WORKSPACE),
        "qmt_install_exists": Path(config["qmt_install"]).is_dir(),
        "backend": config["backend"],
        "bridge": health,
        "broker_enabled": config["broker_enabled"],
        "simulation_account_configured": bool(config["simulation_account"]),
        "packages": {p: importlib.metadata.version(p) for p in ["pandas", "numpy", "xtquant"]},
        "next_step": (
            "Bridge ready. Validate real history with qmt.ps1 fetch, then run backtest."
            if health.get("ready")
            else "Load qmt_bootstrap.py in QMT, compile, click Run (not Backtest), then wait for the timer heartbeat."
        ),
    }
    atomic_json(runtime_dir(config) / "doctor.json", report)
    show(report)


def fetch(config, args):
    start, end = args.start or config["start"], args.end or config["end"]
    if pd.Timestamp(start) > pd.Timestamp(end) or pd.Timestamp(end).date() >= now().date():
        raise ValueError("History requires start <= end < today (completed daily bars only)")
    client = data_client(config)
    bars = client.history(config["symbols"], start, end, download=args.download)
    for symbol, frame in bars.items():
        if frame.index.min() < pd.Timestamp(start) or frame.index.max() > pd.Timestamp(end):
            raise ValueError(f"{symbol}: QMT returned bars outside the requested date range")
    calendar = client.calendar(start, end)
    if not calendar or any(list(b.index.strftime("%Y-%m-%d")) != calendar for b in bars.values()):
        raise ValueError("QMT history differs from the expected trading calendar")
    folder = save_history(
        config, bars, start, end, "QMT_" + config["backend"], trading_dates=calendar
    )
    show({"data": folder, "rows": {s: len(b) for s, b in bars.items()}})


def historical(config, args):
    if not args.data:
        raise ValueError("Use --data with the history folder printed by fetch")
    from .services import backtest

    show(backtest(args.data, getattr(args, "profile", None)))


def live_inputs(config, client):
    current = now()
    end = (current - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    bars = client.history(config["symbols"], config["start"], end)
    prices = close_matrix(bars)
    prices = prices.loc[prices.index < pd.Timestamp(current.date())]
    expected = client.previous_session(end)
    if prices.empty or prices.index[-1] != expected:
        raise ValueError(
            "History is missing the latest completed session; download QMT daily data first"
        )
    quotes = client.quotes(config["symbols"])
    marks = {}
    for symbol in config["symbols"]:
        quote = quotes[symbol]
        age = time.time() - float(quote["time"]) / 1000
        mark = float(quote["lastPrice"])
        if not 0 <= age <= config["max_quote_age_seconds"] or not math.isfinite(mark) or mark <= 0:
            raise ValueError(
                f"{symbol}: stale/invalid quote; paper/broker execution requires fresh session data"
            )
        marks[symbol] = mark
    from .execution import reference_prices

    if config.get("execution_policy") == "session_open_reference":
        from .execution import check_window

        check_window(current, "session_open_reference")
        marks = reference_prices(quotes, "session_open_reference")
    return completed_weights(strategy(config), prices), marks


def session_open():
    current = now()
    clock = current.strftime("%H:%M:%S")
    return current.weekday() < 5 and (
        "09:30:00" <= clock < "11:30:00" or "13:00:00" <= clock < "14:57:00"
    )


def paper(config, args):
    from .services import paper as run_paper

    if not args.data:
        raise ValueError("Mainline paper requires --data with a sealed reviewed snapshot")
    show(run_paper(args.data, getattr(args, "profile", None)))


def broker(config, args):
    if args.submit:
        from .acceptance import evaluate_run
        from .risk import check_limits

        if not getattr(args, "run", None) or not getattr(args, "data", None):
            raise ValueError(
                "Strategy broker submission requires --run acceptance and --data sealed snapshot"
            )
        if not evaluate_run(args.run, getattr(args, "evidence", None)).get("eligible"):
            raise ValueError("Prelive acceptance is blocked; strategy batch submission refused")
        check_limits(config.get("risk_limits", {}))
        frozen = json.loads((Path(args.run) / "manifest.json").read_text(encoding="utf-8-sig"))
        current = run_identity(config, strategy(config), {})
        if current["deployment_identity"] != frozen["deployment_identity"]:
            raise ValueError("Broker profile differs from the accepted deployment identity")
    client = BridgeClient(config)
    fingerprint = hashlib.sha256(config["name"].encode()).hexdigest()[:10]
    identity = "etf_" + now().strftime("%Y%m%d") + "_" + fingerprint
    previous = runtime_dir(config) / "responses" / (identity + ".json")
    if args.submit and previous.exists():
        show(json.loads(previous.read_text(encoding="utf-8-sig")))
        return
    weights, marks = live_inputs(config, client)
    if args.submit:
        from .connection import load_history
        from .market import signal_matrix

        bars, snapshot_manifest = load_history(args.data, config["symbols"])
        if snapshot_manifest.get(
            "corporate_actions_status"
        ) != "verified" or not snapshot_manifest.get("trading_dates"):
            raise ValueError("Broker strategy requires a reviewed snapshot and trading calendar")
        expected = client.previous_session((now() - pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
        if any(frame.index[-1] != expected for frame in bars.values()):
            raise ValueError("Broker snapshot is missing the latest completed session")
        weights = completed_weights(
            strategy(config), signal_matrix(bars, snapshot_manifest.get("corporate_actions", []))
        )
    snapshot = client.account()
    positions, available = {}, {}
    for p in snapshot["positions"]:
        symbol = str(p["m_strInstrumentID"]) + "." + str(p["m_strExchangeID"])
        if symbol not in config["symbols"]:
            raise ValueError(
                "Broker account holds assets outside strategy universe; use a dedicated simulation account"
            )
        positions[symbol] = int(p["m_nVolume"])
        available[symbol] = int(p["m_nCanUseVolume"])
    portfolio = Portfolio(snapshot["cash"], positions, available)
    orders = plan_orders(weights, marks, portfolio, use_sale_proceeds=False, **costs(config))
    if args.submit:
        from .risk import validate_orders

        validate_orders(weights, orders, portfolio.equity(marks), config["risk_limits"])
    plan = {
        "id": identity,
        "created": now().isoformat(),
        "weights": weights,
        "orders": orders,
        "available_cash": snapshot["cash"],
        "submit": args.submit,
    }
    atomic_json(runtime_dir(config) / "latest_plan.json", plan)
    if not args.submit:
        show(dict(plan, message="委托预览；使用 broker --submit 才向配置的券商模拟账号发送"))
        return
    if not config["broker_enabled"] or not config["simulation_account"]:
        raise ValueError("Run configure-sim with the simulation account ID before broker --submit")
    if not session_open():
        raise ValueError("Outside continuous trading session")
    if not orders:
        show({"message": "无需委托"})
        return
    response = client.request(
        "submit", request_id=identity, orders=orders, account=config["simulation_account"]
    )
    show(response)


def broker_test(config, args):
    """Preview or submit exactly one 100-share simulation validation order per day."""
    if not config["broker_enabled"] or not config["simulation_account"]:
        raise ValueError("Run configure-sim --account-id with the simulation account first")
    root = runtime_dir(config)
    key = config["name"] + ":" + config["simulation_account"]
    identity = (
        "check_" + now().strftime("%Y%m%d") + "_" + hashlib.sha256(key.encode()).hexdigest()[:10]
    )
    previous = root / "responses" / (identity + ".json")
    if args.submit and previous.exists():
        show(json.loads(previous.read_text(encoding="utf-8-sig")))
        return
    client = BridgeClient(config)
    health = client.health()
    if not all(health.get(key) for key in ("ready", "simulation_runtime", "model_bound")):
        raise ValueError(
            "Run the bridge in simulation QMT Model Trading and bind the configured account"
        )
    if not session_open():
        raise ValueError("Validation order requires a continuous trading session")
    symbol = args.symbol or config["symbols"][0]
    if symbol not in config["symbols"]:
        raise ValueError("Validation symbol must belong to the ETF allowlist")
    snapshot = client.account()
    quote = client.quotes([symbol])[symbol]
    order = validation_order(config, symbol, quote, snapshot["cash"], now=time.time())
    plan = {
        "id": identity,
        "created": now().isoformat(),
        "orders": [order],
        "available_cash": snapshot["cash"],
        "submit": args.submit,
        "purpose": "One-lot broker SIMULATION connectivity validation",
    }
    atomic_json(root / "latest_validation_plan.json", plan)
    if not args.submit:
        show(
            dict(
                plan,
                message="Preview only. broker-test --submit sends one 100-share simulation BUY.",
            )
        )
        return
    response = client.request(
        "submit", request_id=identity, orders=[order], account=config["simulation_account"]
    )
    show(response)


def reconcile(config, args):
    """Query actual broker records, correlate request remarks and save a read-only report."""
    root = runtime_dir(config)
    identity = args.request_id
    if not identity:
        candidates = [
            p
            for p in (root / "latest_validation_plan.json", root / "latest_plan.json")
            if p.exists()
        ]
        if not candidates:
            raise ValueError("No broker plan; run broker-test or supply --request-id")
        plan = json.loads(
            max(candidates, key=lambda p: p.stat().st_mtime).read_text(encoding="utf-8-sig")
        )
        identity = plan["id"]
    if not re.fullmatch(r"[A-Za-z0-9_]{1,100}", identity):
        raise ValueError("Invalid request ID")
    path = root / "requests" / (identity + ".json")
    if not path.exists():
        show(
            {
                "id": identity,
                "state": "not_submitted",
                "message": "No submitted mailbox request for this plan",
            }
        )
        return
    request = json.loads(path.read_text(encoding="utf-8-sig"))
    if request.get("action") != "submit" or request.get("account") != config["simulation_account"]:
        raise ValueError("Request must be a submission for the configured simulation account")
    response_path = root / "responses" / (identity + ".json")
    response = (
        json.loads(response_path.read_text(encoding="utf-8-sig")) if response_path.exists() else {}
    )
    snapshot = BridgeClient(config).account()
    atomic_json(root / "account_snapshot.json", snapshot)
    report = reconcile_orders(request, response, snapshot)
    report["queried_at"] = now().isoformat()
    report["source"] = "QMT_bridge"
    report["raw"] = {"request": request, "response": response, "snapshot": snapshot}
    report["run_identity"] = getattr(args, "run_identity", None)
    atomic_json(root / "reconciliations" / (identity + ".json"), report)
    show(report)


def status(config, args):
    root = runtime_dir(config)
    report = {"bridge": BridgeClient(config).health()}
    paper_path = root / ("paper_" + config["name"] + ".sqlite")
    if paper_path.exists():
        report["paper"] = {
            "account": asdict(PaperStore(paper_path, config["initial_cash"]).load()),
            "file": str(paper_path),
        }
    if (root / "latest_validation_plan.json").exists():
        check = json.loads((root / "latest_validation_plan.json").read_text(encoding="utf-8-sig"))
        report["latest_validation_plan"] = check
        check_report = root / "reconciliations" / (check["id"] + ".json")
        if check_report.exists():
            report["latest_validation_reconciliation"] = json.loads(
                check_report.read_text(encoding="utf-8-sig")
            )
    if (root / "latest_plan.json").exists():
        plan = json.loads((root / "latest_plan.json").read_text(encoding="utf-8-sig"))
        report["latest_plan"] = plan
        response = root / "responses" / (plan["id"] + ".json")
        report["latest_response"] = (
            json.loads(response.read_text(encoding="utf-8-sig"))
            if response.exists()
            else "not submitted or pending"
        )
    show(report)


def main():
    parser = argparse.ArgumentParser(description="本地 QMT ETF 回测与模拟交易")
    parser.add_argument(
        "command",
        choices=[
            "doctor",
            "demo",
            "fetch",
            "backtest",
            "paper",
            "account",
            "broker",
            "broker-test",
            "reconcile",
            "status",
            "configure-sim",
            "import-history",
            "attach-actions",
            "connectivity",
            "acceptance",
            "mark-close",
        ],
    )
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--data")
    parser.add_argument("--profile")
    parser.add_argument("--run")
    parser.add_argument("--run-identity")
    parser.add_argument("--evidence")
    parser.add_argument("--actions-review")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--symbol", help="ETF symbol for the one-lot broker-test")
    parser.add_argument(
        "--request-id", help="Submission ID to reconcile; defaults to the latest plan"
    )
    parser.add_argument("--account-id", help="仅本地保存的券商模拟账号；不输入密码")
    args = parser.parse_args()
    try:
        from .services import workspace_config

        config = workspace_config(args.profile)
        if args.command == "acceptance":
            from .acceptance import evaluate_run

            if not args.run:
                raise ValueError("acceptance requires --run")
            result = evaluate_run(args.run, args.evidence)
            show(result)
            return 0 if result["eligible"] else 3
        if args.command == "connectivity":
            from .services import connectivity

            result = connectivity(args.profile)
            show(result)
            return 0 if result["passed"] else 2
        if args.command == "import-history":
            show({"data": str(import_history(config, args.data))})
            return 0
        if args.command == "attach-actions":
            from .services import attach_actions

            show({"data": str(attach_actions(config, args.data, args.actions_review))})
            return 0
        if args.command == "mark-close":
            from .services import paper as mark_paper

            show(mark_paper(args.data, args.profile, close=True))
            return 0
        if args.command == "configure-sim":
            if not args.account_id or not args.account_id.isalnum():
                raise ValueError("Supply --account-id with your simulation account ID")
            path = WORKSPACE / "_framework/configs/qmt.local.json"
            private = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            private.update(simulation_account=args.account_id, broker_enabled=True)
            atomic_json(path, private)
            show(
                {
                    "message": "模拟账号已保存到本地配置；在模拟 QMT 模型交易中绑定同一账号。不会自动发送委托。"
                }
            )
        elif args.command == "doctor":
            doctor(config)
        elif args.command == "demo":
            demo(config)
        elif args.command == "account":
            snapshot = BridgeClient(config).account()
            atomic_json(runtime_dir(config) / "account_snapshot.json", snapshot)
            show(snapshot)
        else:
            {
                "fetch": fetch,
                "backtest": historical,
                "paper": paper,
                "broker": broker,
                "broker-test": broker_test,
                "reconcile": reconcile,
                "status": status,
            }[args.command](config, args)
        return 0
    except (ValueError, ConnectionError, TimeoutError, RuntimeError, KeyError, OSError) as error:
        print(f"QMT: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
