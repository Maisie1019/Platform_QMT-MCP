"""The research workspace supplies existing strategy/model assets, not another engine."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(1, os.environ.get("QUANTQMT_WORKSPACE", "E:/quantcode"))
