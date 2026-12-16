"""发布前模型许可门：缺结论、待复核或受限未裁决一律失败。

台账唯一真相源：``docs/model_licenses.json``。本脚本只读台账与内置模型清单，
不联网、不修改文件；CI 与 release 共用同一判据。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SERVICE = REPO / "service"
if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))

from dramaclip.infra.model_manager.registry import builtin_specs  # noqa: E402

LEDGER = REPO / "docs" / "model_licenses.json"
ROOT_LICENSE = REPO / "LICENSE"
RUNTIME_ASSETS = {
    "indextts-src",
    "cosyvoice-src",
    "matcha-tts",
    "acestep-src",
    "audiocpp-src",
    "demucs-htdemucs",
    "uvr-mdxnet-kara-2",
}


def _required_ids() -> set[str]:
    return {spec.model_id for spec in builtin_specs() if spec.sources()} | RUNTIME_ASSETS


def validate(ledger: dict[str, Any], root_license: str, docs_text: str) -> list[str]:
    """返回阻断错误；空列表代表许可门通过。"""
    errors: list[str] = []
    if ledger.get("schema_version") != 1:
        errors.append("台账 schema_version 必须为 1")
    if ledger.get("root_project_license") != "MIT":
        errors.append("台账 root_project_license 必须为 MIT")
    if "MIT License" not in root_license:
        errors.append("根 LICENSE 缺失或不是 MIT License")
    if "仓库暂无 LICENSE" in docs_text:
        errors.append("docs/model_licenses.md 仍含过时的“仓库暂无 LICENSE”说明")
    if "根 LICENSE" not in docs_text or "模型许可" not in docs_text:
        errors.append("docs/model_licenses.md 必须区分根 LICENSE 与模型许可")

    models = ledger.get("models")
    if not isinstance(models, dict):
        return ["台账 models 必须是对象"]

    missing = sorted(_required_ids() - set(models))
    if missing:
        errors.append("缺许可结论：" + "、".join(missing))

    for model_id in sorted(_required_ids() & set(models)):
        item = models[model_id]
        if not isinstance(item, dict):
            errors.append(f"{model_id}: 许可条目必须是对象")
            continue
        license_name = str(item.get("license") or "").strip()
        status = str(item.get("status") or "").strip()
        evidence = item.get("evidence")
        if not license_name:
            errors.append(f"{model_id}: 缺 license")
        if status not in {"approved", "restricted", "pending"}:
            errors.append(f"{model_id}: status 非法：{status!r}")
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{model_id}: 缺 evidence")
        if status == "pending":
            errors.append(f"{model_id}: 待复核，禁止发布")
            continue
        if item.get("release_allowed") is not True:
            errors.append(f"{model_id}: release_allowed 必须为 true")
        if status == "restricted":
            if not str(item.get("decision") or "").strip():
                errors.append(f"{model_id}: 受限模型缺业主裁决 decision")
            triggers = item.get("reevaluate_triggers")
            if not isinstance(triggers, list) or not triggers:
                errors.append(f"{model_id}: 受限模型缺 reevaluate_triggers")
    return errors


def main() -> int:
    try:
        ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[licenses] 台账读取失败：{exc}", file=sys.stderr)
        return 1
    if not isinstance(ledger, dict):
        print("[licenses] 台账根节点必须是对象", file=sys.stderr)
        return 1
    docs = REPO / "docs" / "model_licenses.md"
    errors = validate(
        ledger,
        ROOT_LICENSE.read_text(encoding="utf-8") if ROOT_LICENSE.is_file() else "",
        docs.read_text(encoding="utf-8") if docs.is_file() else "",
    )
    if errors:
        for error in errors:
            print(f"[licenses] BLOCK: {error}", file=sys.stderr)
        return 1
    print(f"[licenses] OK: {len(_required_ids())} 个模型/运行时资产均有许可结论")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
