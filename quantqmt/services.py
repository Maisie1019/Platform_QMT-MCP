"""MCP and CLI share these bounded workflows, not separate strategy engines."""

import json
import sys
from pathlib import Path

import pandas as pd

from .connection import atomic_json, data_client, load_history, read_config, runtime_dir
from .engine import replay
from .execution import check_window, reference_prices, validate_instruments
from .provenance import file_hash, fingerprint, run_identity
from .risk import check_limits
from .storage import PaperStore


def workspace_config(profile=None):
    config = read_config(profile)
    workspace = str(Path(config["workspace"]).resolve())
    if workspace not in sys.path:
        sys.path.insert(0, workspace)
    return config


def backtest(data_dir, profile=None):
    from .cli import costs, save_result, strategy

    config = workspace_config(profile)
    bars, manifest = load_history(data_dir, config["symbols"])
    model = strategy(config)
    identity = run_identity(config, model, manifest)
    if not manifest["source"].startswith("QMT_"):
        raise ValueError("Formal replay requires QMT provenance; use demo for synthetic data")
    if any(
        b.index.max().date() >= pd.Timestamp.now(tz="Asia/Shanghai").date() for b in bars.values()
    ):
        raise ValueError("Incomplete/future daily bars cannot enter a historical replay")
    result = replay(
        bars,
        model,
        initial_cash=config["initial_cash"],
        max_participation=config.get("max_participation", 0.1),
        volume_multiplier=config.get("volume_multiplier", 100),
        corporate_actions=manifest.get("corporate_actions", []),
        **costs(config),
    )
    from .market import signal_matrix
    from .strategy_audit import audit_strategy

    result["strategy_parity"] = pd.DataFrame(
        [
            audit_strategy(
                lambda: strategy(config), signal_matrix(bars, manifest.get("corporate_actions", []))
            )
        ]
    )
    folder, metrics = save_result(config, result, manifest, identity=identity)
    return {"output": str(folder), "metrics": metrics, "data": str(Path(data_dir).resolve())}


def attach_actions(config, data_dir, review_path):
    from .connection import save_history
    from .evidence import reference

    bars, source = load_history(data_dir, config["symbols"])
    review_path = Path(review_path).resolve()
    review = json.loads(review_path.read_text(encoding="utf-8-sig"))
    reference(review["source"])
    if not review.get("reviewed_by") or review.get("verdict") != "APPROVE":
        raise ValueError("Corporate actions need a named, source-backed review")
    if review["start"] > source["start"] or review["end"] < source["end"]:
        raise ValueError("Actions review does not cover the entire snapshot")
    events = review["events"]
    if len({e["id"] for e in events}) != len(events) or any(
        e["symbol"] not in bars for e in events
    ):
        raise ValueError("Duplicate/unknown corporate-action identity")
    output = save_history(
        config,
        bars,
        source["start"],
        source["end"],
        source["source"],
        trading_dates=source.get("trading_dates"),
        actions=events,
    )
    path = output / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest.update(
        corporate_actions_status="verified",
        actions_review={"path": str(review_path), "sha256": file_hash(review_path)},
        instrument_rules=review.get("instrument_rules"),
    )
    atomic_json(path, manifest)
    return output


def connectivity(profile=None):
    """Real requests only; an offline result is saved as a failure, never replaced."""
    from .cli import now

    config = workspace_config(profile)
    client = data_client(config)
    result = {"checked_at": now().isoformat(), "scope": "READ_ONLY_NO_ORDERS", "checks": {}}
    for name, call in (
        ("bridge", lambda: client.health()),
        (
            "calendar",
            lambda: client.calendar(
                config["start"], (now() - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            ),
        ),
        ("quotes", lambda: client.quotes(config["symbols"])),
        (
            "history",
            lambda: {
                s: {"rows": len(b), "last": str(b.index[-1].date())}
                for s, b in client.history(
                    config["symbols"],
                    config["start"],
                    (now() - pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
                ).items()
            },
        ),
        ("metadata", lambda: client.metadata(config["symbols"])),
    ):
        try:
            value = call()
            passed = value.get("ready", False) if name == "bridge" else bool(value)
            if name == "quotes":
                passed = all(
                    0
                    <= now().timestamp() - float(q.get("time", 0)) / 1000
                    <= config["max_quote_age_seconds"]
                    for q in value.values()
                )
            result["checks"][name] = {"passed": passed, "result": value}
        except (
            ValueError,
            RuntimeError,
            OSError,
            ConnectionError,
            TimeoutError,
            AttributeError,
        ) as error:
            result["checks"][name] = {"passed": False, "error": str(error)}
    result["passed"] = all(c["passed"] for c in result["checks"].values())
    output = runtime_dir(config) / ("connectivity_" + now().strftime("%Y%m%d_%H%M%S") + ".json")
    atomic_json(output, result)
    return {**result, "output": str(output)}


def paper(data_dir, profile=None, *, close=False):
    from .cli import costs, now, session_open, strategy
    from .market import completed_weights, signal_matrix

    config = workspace_config(profile)
    limits = check_limits(config.get("risk_limits", {}))
    rules = validate_instruments(config.get("instrument_rules", {}), config["symbols"])
    bars, source = load_history(data_dir, config["symbols"])
    if source.get("instrument_rules") != rules:
        raise ValueError("Snapshot instrument review differs from configured rules")
    if source.get("corporate_actions_status") != "verified" or not source.get("trading_dates"):
        raise ValueError("Paper requires verified corporate actions and a vendor trading calendar")
    model = strategy(config)
    version = run_identity(config, model, {})["deployment_identity"]
    path = runtime_dir(config) / ("paper_" + config["name"] + "_v2.sqlite")
    store = PaperStore(path, config["initial_cash"])
    store.bind(version)
    if close:
        day = min(str(b.index[-1].date()) for b in bars.values())
        if pd.Timestamp(day).date() >= now().date():
            raise ValueError("Closing marks require a completed session snapshot")
        marks = {s: float(b.loc[day, "close"]) for s, b in bars.items()}
        return store.mark(
            day,
            marks,
            day + "T15:00:00+08:00",
            final=True,
            limits=limits,
            actions=source.get("corporate_actions", []),
            source={
                "kind": "QMT_completed_daily",
                "received_at": source["fetched_at"],
                "manifest": {
                    "path": str(Path(data_dir).resolve() / "manifest.json"),
                    "sha256": file_hash(Path(data_dir) / "manifest.json"),
                },
            },
        )
    if not session_open():
        raise ValueError("Paper execution requires a continuous trading session")
    check_window(now(), config.get("execution_policy", "current_quote"))
    client = data_client(config)
    latest = client.previous_session((now() - pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    if any(b.index[-1] != latest for b in bars.values()):
        raise ValueError("Snapshot does not contain the latest completed session")
    quotes = client.quotes(config["symbols"])
    if set(quotes) != set(config["symbols"]):
        raise ValueError("Quote universe is incomplete")
    if any(
        not 0
        <= now().timestamp() - float(q.get("time", 0)) / 1000
        <= config["max_quote_age_seconds"]
        for q in quotes.values()
    ):
        raise ValueError("Stale paper quotes")
    marks = {s: float(q["lastPrice"]) for s, q in quotes.items()}
    reference = reference_prices(quotes, config.get("execution_policy", "current_quote"))
    quote_time = min(float(q["time"]) for q in quotes.values())
    stamp = pd.Timestamp(quote_time, unit="ms", tz="UTC").tz_convert("Asia/Shanghai").isoformat()
    store.mark(
        str(now().date()),
        marks,
        stamp,
        limits=limits,
        actions=source.get("corporate_actions", []),
        source={"kind": "QMT_tick"},
    )
    with store.connect() as db:
        previous = db.execute(
            "SELECT data FROM rebalances WHERE day=?", (str(now().date()),)
        ).fetchone()
    data_identity = fingerprint(source["sha256"])
    if previous:
        previous = json.loads(previous[0])
        if previous.get("data_identity") != data_identity:
            raise ValueError("Same-day signal data revision conflict; inspect before any new order")
        return {"file": str(path), "result": None, "status": store.status()}
    weights = completed_weights(model, signal_matrix(bars, source.get("corporate_actions", [])))
    result = store.rebalance(
        str(now().date()),
        weights,
        reference,
        limits=limits,
        version=version,
        data_identity=data_identity,
        actions=source.get("corporate_actions", []),
        quotes=quotes,
        max_participation=config.get("max_participation", 0.1),
        volume_multiplier=config.get("volume_multiplier", 100),
        **costs(config),
    )
    return {"file": str(path), "result": result, "status": store.status()}
