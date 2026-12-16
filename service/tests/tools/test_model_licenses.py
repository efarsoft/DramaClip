"""发布前模型许可门：缺结论、待复核、受限未裁决都必须阻断。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import cast

from tools import verify_model_licenses as licenses

REPO = Path(__file__).resolve().parents[3]


def _ledger() -> dict[str, object]:
    return json.loads((REPO / "docs" / "model_licenses.json").read_text(encoding="utf-8"))


def _docs() -> str:
    return (REPO / "docs" / "model_licenses.md").read_text(encoding="utf-8")


def _root_license() -> str:
    return (REPO / "LICENSE").read_text(encoding="utf-8")


def _models(ledger: dict[str, object]) -> dict[str, dict[str, object]]:
    models = ledger["models"]
    assert isinstance(models, dict)
    return cast(dict[str, dict[str, object]], models)


def test_current_ledger_passes_release_gate() -> None:
    assert licenses.validate(_ledger(), _root_license(), _docs()) == []


def test_missing_model_conclusion_blocks_release() -> None:
    ledger = _ledger()
    del _models(ledger)["faster-whisper-base"]
    errors = licenses.validate(ledger, _root_license(), _docs())
    assert any("faster-whisper-base" in error for error in errors)


def test_pending_model_blocks_release() -> None:
    ledger = _ledger()
    _models(ledger)["sensevoice-small"]["status"] = "pending"
    errors = licenses.validate(ledger, _root_license(), _docs())
    assert any("sensevoice-small" in error and "禁止发布" in error for error in errors)


def test_restricted_model_requires_owner_decision_and_triggers() -> None:
    ledger = _ledger()
    item = _models(ledger)["audiocpp-indextts2"]
    item.pop("decision", None)
    item.pop("reevaluate_triggers", None)
    errors = licenses.validate(ledger, _root_license(), _docs())
    assert any("audiocpp-indextts2" in error and "decision" in error for error in errors)
    assert any("audiocpp-indextts2" in error and "reevaluate_triggers" in error for error in errors)


def test_root_license_and_model_license_must_stay_distinct() -> None:
    ledger = copy.deepcopy(_ledger())
    ledger["root_project_license"] = "Apache-2.0"
    errors = licenses.validate(ledger, _root_license(), _docs())
    assert any("root_project_license" in error for error in errors)
    assert any("根 LICENSE" in error for error in licenses.validate(_ledger(), "", _docs()))
