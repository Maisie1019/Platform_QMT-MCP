import pytest

from quantqmt.cli import save_result


def test_code_drift_during_execution_cannot_produce_a_frozen_result(tmp_path):
    source = tmp_path / "strategy.py"
    source.write_text("changed after the run started", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        save_result({}, {}, {}, identity={"code_sha256": {str(source): "different-start-hash"}})
