"""Validate bound research reviews and runtime records; never generate approvals."""

import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from .broker_validation import reconcile_orders
from .provenance import file_hash, fingerprint


def reference(entry):
    path = Path(entry["path"]).resolve()
    if file_hash(path) != entry["sha256"]:
        raise ValueError("Evidence file hash mismatch: " + path.name)
    return path


def bound_json(entry, identity):
    payload = json.loads(reference(entry).read_text(encoding="utf-8-sig"))
    if payload.get("run_identity") != identity["identity"]:
        raise ValueError("Evidence belongs to another frozen run")
    if payload.get("artifact_identity") != fingerprint(identity.get("artifacts", {})):
        raise ValueError("Evidence does not bind the exact reviewed output artifacts")
    return payload


def research_review(entry, identity):
    review = bound_json(entry, identity)
    if review.get("verdict") != "APPROVE" or not review.get("reviewed_by"):
        raise ValueError("An independent named reviewer must approve the research")
    returns = pd.read_csv(reference(review["oos_returns"]))
    dates = pd.to_datetime(returns["date"])
    net = pd.to_numeric(returns["net_return"], errors="raise")
    thresholds = identity["config"]["acceptance_thresholds"]
    if not isinstance(thresholds["min_oos_sessions"], int) or thresholds["min_oos_sessions"] < 2:
        raise ValueError("OOS minimum observations must be explicitly declared and at least two")
    if not all(
        isinstance(thresholds[k], (int, float)) and math.isfinite(thresholds[k])
        for k in ("min_oos_sharpe", "max_oos_drawdown")
    ):
        raise ValueError("Finite research thresholds are required")
    if (
        dates.duplicated().any()
        or not dates.is_monotonic_increasing
        or dates.min() <= pd.Timestamp(review["train_end"])
    ):
        raise ValueError("OOS timestamps overlap training or are invalid")
    if dates.max().date() >= pd.Timestamp.now(tz="Asia/Shanghai").date():
        raise ValueError("OOS includes incomplete/future sessions")
    if (
        not all(math.isfinite(v) and v > -1 for v in net)
        or len(net) < thresholds["min_oos_sessions"]
    ):
        raise ValueError("OOS observations invalid/insufficient")
    sharpe = float(net.mean() / net.std(ddof=1) * 252**0.5) if net.std(ddof=1) else 0.0
    nav = (1 + net).cumprod()
    drawdown = float((nav / nav.cummax().clip(lower=1) - 1).min())
    if (
        not math.isfinite(sharpe)
        or sharpe < thresholds["min_oos_sharpe"]
        or -drawdown > thresholds["max_oos_drawdown"]
    ):
        raise ValueError("OOS fails the declared research thresholds")
    for key in ("cost_stress", "delay_stress", "causality", "independent_metrics"):
        proof = bound_json(review[key], identity)
        if proof.get("verdict") != "APPROVE" or not proof.get("reviewed_by"):
            raise ValueError("Missing independently reviewed " + key)
    return f"{len(net)} dated OOS observations and bound independent reviews"


def paper_observation(entry, identity):
    proof = bound_json(entry, identity)
    path = reference(proof["ledger"])
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        version = db.execute("SELECT data FROM controls WHERE key='version'").fetchone()
        marks = [json.loads(r[0]) for r in db.execute("SELECT data FROM marks ORDER BY day")]
        rebalances = [
            json.loads(r[0]) for r in db.execute("SELECT data FROM rebalances ORDER BY day")
        ]
        halted = db.execute("SELECT 1 FROM controls WHERE key='halt'").fetchone()
    reference(proof["ledger"])
    if not version or json.loads(version[0]) != identity["deployment_identity"] or halted:
        raise ValueError("Paper ledger has another deployment identity or a latched halt")
    from .execution import reference_prices

    required_sessions = identity["config"].get("min_paper_sessions", 20)
    if not isinstance(required_sessions, int) or required_sessions < 20:
        raise ValueError("Paper observation requires at least 20 actual trading sessions")
    if len({r["day"] for r in rebalances}) < required_sessions:
        raise ValueError("Insufficient actual strategy rebalance observations")

    for result in rebalances:
        quotes = result.get("quotes")
        if not quotes or result.get("version") != identity["deployment_identity"]:
            raise ValueError("Paper rebalance has no captured quotes/deployment identity")
        if set(quotes) != set(identity["config"]["symbols"]) or any(
            pd.Timestamp(q["time"], unit="ms", tz="UTC")
            .tz_convert("Asia/Shanghai")
            .strftime("%Y-%m-%d")
            != result["day"]
            for q in quotes.values()
        ):
            raise ValueError("Paper quote date/universe differs from the actual strategy session")
        reference_prices(quotes, "session_open_reference")
    marks = [m for m in marks if m["final"]]
    if len(marks) < required_sessions:
        raise ValueError("Insufficient actual closing-mark sessions")
    calendar = json.loads(reference(proof["calendar"]).read_text(encoding="utf-8-sig"))
    expected = [d for d in calendar["trading_dates"] if marks[0]["day"] <= d <= marks[-1]["day"]]
    if [m["day"] for m in marks] != expected:
        raise ValueError("Paper observation has missing/extra trading sessions")
    for mark in marks:
        source = mark.get("source") or {}
        if source.get("kind") != "QMT_completed_daily":
            raise ValueError("A synthetic/intraday mark is not a QMT closing observation")
        manifest_path = reference(source["manifest"])
        from .connection import load_history

        snapshot, loaded = load_history(manifest_path.parent, identity["config"]["symbols"])
        if not loaded.get("source", "").startswith("QMT_"):
            raise ValueError(
                "Synthetic closing snapshots cannot establish actual paper observation"
            )
        if any(
            abs(mark["marks"][s] - float(b.loc[mark["day"], "close"])) > 1e-9
            for s, b in snapshot.items()
        ):
            raise ValueError("Paper marks disagree with sealed vendor closing bars")
        if (
            abs(
                mark["cash"]
                + sum(q * mark["marks"][s] for s, q in mark["positions"].items())
                + mark["receivables"]
                - mark["equity"]
            )
            > 1e-6
        ):
            raise ValueError("Paper NAV reconciliation mismatch")
    drill = bound_json(proof["incident_drill"], identity)
    required = {"restart_idempotency", "stale_data_halt", "loss_halt", "disconnect_recovery"}
    if drill.get("verdict") != "APPROVE" or not required <= set(
        drill.get("verified_scenarios", [])
    ):
        raise ValueError("Actual incident/recovery drills require review")
    return f"{len(marks)} actual closing marks, stable identity, account reconciliation and drills"


def broker_lifecycle(entries, identity):
    states, recovered = set(), False
    account = None
    for entry in entries:
        proof = bound_json(entry, identity)
        if proof.get("source") != "QMT_bridge" or not proof.get("queried_at"):
            raise ValueError("Broker evidence must be captured by the actual QMT query path")
        raw = proof["raw"]
        account = account or raw["request"]["account"]
        if raw["request"]["account"] != account:
            raise ValueError("Broker lifecycle mixes accounts")
        result = reconcile_orders(raw["request"], raw["response"], raw["snapshot"])
        states.add(result["state"])
        recovered |= raw["response"].get("state") == "uncertain" and result["state"] == "filled"
    if not {"filled", "partially_filled", "cancelled", "rejected"} <= states or not recovered:
        raise ValueError("Missing actual fill/partial/cancel/reject/uncertain-recovery evidence")
    return "Broker lifecycle states recomputed from bound raw orders/deals"


def external_checks(path, identity):
    try:
        evidence = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if evidence.get("run_identity") != identity["identity"]:
            raise ValueError("Evidence index belongs to another frozen run")
    except (OSError, ValueError, KeyError) as error:
        return {
            k: (False, str(error))
            for k in ("research_review", "paper_observation", "broker_lifecycle")
        }
    results = {}
    for key, check in (
        ("research_review", research_review),
        ("paper_observation", paper_observation),
        ("broker_lifecycle", broker_lifecycle),
    ):
        try:
            results[key] = (True, check(evidence[key], identity))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            results[key] = (False, str(error))
    return results
