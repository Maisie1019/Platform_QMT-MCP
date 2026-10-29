"""File mailbox for full QMT; optional native xtquant data backend."""

from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from pathlib import Path

import pandas as pd

from .market import normalize_bars, session_date
from .provenance import file_hash

WORKSPACE = Path(os.environ.get("QUANTQMT_WORKSPACE", "E:/quantcode")).resolve()
CONFIG_PATH = WORKSPACE / "_framework/configs/qmt.json"


def read_config(profile=None):
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    local = CONFIG_PATH.with_name("qmt.local.json")
    if local.exists():
        config.update(json.loads(local.read_text(encoding="utf-8-sig")))
    if profile:
        # Profiles configure research identity/risk; private account settings stay local.
        override = json.loads(Path(profile).read_text(encoding="utf-8-sig"))
        if {"broker_enabled", "simulation_account", "qmt_install", "workspace"} & set(override):
            raise ValueError("Research profiles cannot change broker/account/workspace settings")
        config.update(override)
    if not re.fullmatch(r"[\w-]{1,80}", config["name"]):
        raise ValueError("name must be a simple strategy name, not a path")
    if not config["symbols"] or len(set(config["symbols"])) != len(config["symbols"]):
        raise ValueError("symbols must be nonempty and unique")
    if not all(re.fullmatch(r"(51\d{4}\.SH|159\d{3}\.SZ)", s) for s in config["symbols"]):
        raise ValueError("Only the supported stock ETF allowlist is accepted")
    for key in ["initial_cash", "max_order_value", "max_quote_age_seconds", "request_timeout"]:
        if not math.isfinite(config[key]) or config[key] <= 0:
            raise ValueError(f"Invalid positive configuration: {key}")
    for key in ["commission", "slippage", "max_limit_deviation"]:
        if not math.isfinite(config[key]) or not 0 <= config[key] < 1:
            raise ValueError(f"Invalid fractional configuration: {key}")
    if not math.isfinite(config["min_commission"]) or config["min_commission"] < 0:
        raise ValueError("Invalid minimum commission")
    if type(config["broker_enabled"]) is not bool:
        raise ValueError("broker_enabled must be a JSON boolean")
    return config


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    os.replace(temporary, path)


def runtime_dir(config):
    return Path(config["workspace"]) / "_framework/logs/qmt"


class BridgeClient:
    def __init__(self, config):
        self.config = config
        self.root = runtime_dir(config)

    def health(self):
        path = self.root / "heartbeat.json"
        result = {"ready": False, "reason": "QMT bridge not started"}
        if path.exists():
            result = json.loads(path.read_text(encoding="utf-8-sig"))
            result["ready"] = 0 <= time.time() - result["time"] < 15
            if not result["ready"]:
                result["reason"] = "QMT bridge heartbeat expired or model stopped"
        startup = self.root / "startup.json"
        if not result["ready"] and startup.exists():
            result["startup"] = json.loads(startup.read_text(encoding="utf-8-sig"))
            stage = result["startup"].get("stage")
            if stage == "error":
                result["reason"] = "QMT bridge startup/runtime error; see startup.error"
            elif stage == "loaded":
                result["reason"] = "Bridge source loaded; QMT has not called init yet"
            elif stage in ("initializing", "waiting_for_timer"):
                result["reason"] = (
                    "QMT model initialized; waiting for timer callback (Run, not Backtest)"
                )
        return result

    def request(self, action, request_id=None, **payload):
        if not self.health().get("ready"):
            raise ConnectionError(
                "QMT bridge is offline. Load qmt_bridge.py in QMT and click Run first."
            )
        identity = request_id or uuid.uuid4().hex
        if not identity.replace("_", "").isalnum() or len(identity) > 100:
            raise ValueError("Invalid request ID")
        response_path = self.root / "responses" / (identity + ".json")
        if response_path.exists():
            response = json.loads(response_path.read_text(encoding="utf-8-sig"))
            if response["state"] == "rejected":
                raise RuntimeError(response.get("error", "Bridge rejected the request"))
            return response
        request = dict(
            payload,
            id=identity,
            action=action,
            created=time.time(),
            expires=time.time() + min(self.config["request_timeout"], 60),
        )
        # An existing request is never replaced: a timeout must not renew a stale order.
        pending = self.root / "requests" / (identity + ".json")
        if not pending.exists():
            atomic_json(pending, request)
        deadline = time.monotonic() + self.config["request_timeout"]
        while time.monotonic() < deadline:
            if response_path.exists():
                response = json.loads(response_path.read_text(encoding="utf-8-sig"))
                if response["state"] == "rejected":
                    raise RuntimeError(response.get("error", "Bridge rejected the request"))
                return response
            time.sleep(0.2)
        raise TimeoutError(f"QMT request {identity} timed out; inspect status/QMT before retrying")

    def history(self, symbols, start, end, download=False):
        response = self.request(
            "history",
            symbols=symbols,
            start=start.replace("-", ""),
            end=end.replace("-", ""),
            download=download,
        )
        return {s: normalize_bars(response["data"][s], s) for s in symbols}

    def previous_session(self, end):
        dates = self.request("calendar", end=end.replace("-", ""))["data"]
        if not dates:
            raise ValueError("QMT returned no previous trading session")
        return session_date(dates[-1])

    def calendar(self, start, end):
        dates = self.request(
            "calendar", start=start.replace("-", ""), end=end.replace("-", ""), count=-1
        )["data"]
        return [session_date(d).strftime("%Y-%m-%d") for d in dates]

    def metadata(self, symbols):
        return self.request("metadata", symbols=symbols)["data"]

    def quotes(self, symbols):
        return self.request("quotes", symbols=symbols)["data"]

    def account(self):
        return self.request("account")["data"]


class XtDataClient:
    def __init__(self, config):
        from xtquant import xtdata

        self.xtdata = xtdata
        self.xtdata.connect()

    def history(self, symbols, start, end, download=False):
        start, end = start.replace("-", ""), end.replace("-", "")
        if download:
            for symbol in symbols:
                self.xtdata.download_history_data(symbol, "1d", start, end)
        data = self.xtdata.get_market_data_ex(
            [],
            symbols,
            period="1d",
            start_time=start,
            end_time=end,
            dividend_type="none",
            fill_data=False,
        )
        return {s: normalize_bars(data[s], s) for s in symbols}

    def previous_session(self, end):
        dates = self.xtdata.get_trading_dates("SH", end_time=end.replace("-", ""), count=1)
        if not dates:
            raise ValueError("QMT returned no previous trading session")
        return session_date(dates[-1])

    def calendar(self, start, end):
        return [
            session_date(d).strftime("%Y-%m-%d")
            for d in self.xtdata.get_trading_dates(
                "SH", start_time=start.replace("-", ""), end_time=end.replace("-", "")
            )
        ]

    def quotes(self, symbols):
        return self.xtdata.get_full_tick(symbols)


def data_client(config):
    if config["backend"] == "bridge":
        return BridgeClient(config)
    if config["backend"] == "xtquant":
        return XtDataClient(config)
    raise ValueError("backend must be bridge or xtquant")


def save_history(config, bars, start, end, source, *, trading_dates=None, actions=None):
    folder = (
        Path(config["workspace"])
        / "_framework/data/raw/qmt"
        / (pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6])
    )
    folder.mkdir(parents=True)
    for symbol, frame in bars.items():
        frame.to_csv(folder / (symbol + ".csv"), encoding="utf-8-sig")
    atomic_json(
        folder / "manifest.json",
        {
            "source": source,
            "start": start,
            "end": end,
            "dividend_type": "none",
            "fill_data": False,
            "fetched_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(),
            "symbols": list(bars),
            "rows": {s: len(b) for s, b in bars.items()},
            "schema_version": 2,
            "sha256": {s: file_hash(folder / (s + ".csv")) for s in bars},
            "corporate_actions_status": "unverified",
            "trading_dates": trading_dates,
            "corporate_actions": actions or [],
            "directory": str(folder.resolve()),
        },
    )
    return folder


def load_history(folder, symbols):
    folder = Path(folder).resolve()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
    if manifest.get("corporate_actions_status") == "verified":
        from .evidence import reference

        review = json.loads(reference(manifest["actions_review"]).read_text(encoding="utf-8-sig"))
        reference(review["source"])
        if (
            review.get("verdict") != "APPROVE"
            or not review.get("reviewed_by")
            or review.get("events") != manifest.get("corporate_actions")
            or review["start"] > manifest["start"]
            or review["end"] < manifest["end"]
        ):
            raise ValueError("Corporate-action review identity/coverage conflict")
    if set(symbols) != set(manifest["symbols"]):
        raise ValueError("History manifest symbols do not match the requested universe")
    hashes = manifest.get("sha256", {})
    if not hashes:
        raise ValueError("Legacy history has no integrity hashes; import it into a new snapshot")
    bars = {}
    for s in symbols:
        if not re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", s):
            raise ValueError("Invalid history instrument identity")
        path = folder / (s + ".csv")
        if path.resolve().parent != folder:
            raise ValueError("History path escapes snapshot")
        if hashes.get(s) != file_hash(path):
            raise ValueError(f"{s}: history content hash mismatch")
        frame = normalize_bars(pd.read_csv(path), s)
        if (
            frame.index.min() < pd.Timestamp(manifest["start"])
            or frame.index.max() > pd.Timestamp(manifest["end"])
            or len(frame) != manifest["rows"][s]
        ):
            raise ValueError(f"{s}: history date range/rows violate manifest")
        expected = manifest.get("trading_dates")
        if expected is not None and list(frame.index.strftime("%Y-%m-%d")) != expected:
            raise ValueError(f"{s}: history does not match the declared trading calendar")
        bars[s] = frame
    return bars, manifest


def import_history(config, folder):
    """Seal a NEW copy of a legacy snapshot; never certify or change its source."""
    folder = Path(folder).resolve()
    old = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
    symbols = old["symbols"]
    if set(symbols) != set(config["symbols"]):
        raise ValueError("Legacy history universe differs from configured strategy")
    bars = {s: normalize_bars(pd.read_csv(folder / (s + ".csv")), s) for s in symbols}
    for s, frame in bars.items():
        if frame.index.min() < pd.Timestamp(old["start"]) or frame.index.max() > pd.Timestamp(
            old["end"]
        ):
            raise ValueError("Legacy history violates its declared date range")
        if len(frame) != old["rows"][s]:
            raise ValueError("Legacy history row count mismatch")
    output = save_history(config, bars, old["start"], old["end"], old["source"])
    path = output / "manifest.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    current["imported_from"] = {
        "directory": str(folder),
        "manifest_sha256": file_hash(folder / "manifest.json"),
    }
    atomic_json(path, current)
    return output
