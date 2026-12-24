"""契约同步：Router.method_names 必须与 protocol/schemas 的 x-methods 集合相等；
另外守住「运行时常量 == schema 声明值」这一类无法在运行时读 schema 的重复（docs/04 §5.2）。"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

from dramaclip.api import build_router


def _schema_methods(schema_dir: Path) -> set[str]:
    names: set[str] = set()
    for file in sorted(schema_dir.glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        for method in data.get("x-methods", []):
            names.add(str(method["name"]))
    return names


def _schema_method(schema_dir: Path, name: str) -> dict[str, Any]:
    for file in sorted(schema_dir.glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        for method in data.get("x-methods", []):
            if str(method.get("name")) == name:
                return dict(method)
    raise AssertionError(f"schema 里没有方法 {name}")


def test_router_matches_schemas(repo_root: Path) -> None:
    schema_dir = repo_root / "protocol" / "schemas"
    assert schema_dir.is_dir(), f"schema 目录不存在: {schema_dir}"
    from types import SimpleNamespace

    # 注册阶段不触碰上下文：data_dir 仅被 system.health 惰性读取，空壳给个占位
    context = SimpleNamespace(data_dir=None)
    router = build_router(context, shutdown=lambda: None)  # type: ignore[arg-type]
    assert set(router.method_names) == _schema_methods(schema_dir)


def test_jobs_limit_constants_match_schema(repo_root: Path) -> None:
    """jobs.list 的 limit 钳制值/默认值：schema 是接口真相源，Python 侧只是运行时副本。

    Router 不做 schema 校验，服务端必须自己钳制；而 protocol/schemas/ 不随 sidecar
    打包（scripts/build-service.py 未收录），运行时读不到声明值——所以副本留着，
    一致性由本用例强制。
    """
    from dramaclip.api import jobs as jobs_api

    limit = _schema_method(repo_root / "protocol" / "schemas", "jobs.list")["params"]["properties"][
        "limit"
    ]
    assert limit["maximum"] == jobs_api._LIMIT_MAX
    assert limit["default"] == jobs_api._LIMIT_DEFAULT


def test_plan_variants_params_match_runtime_inputs(repo_root: Path) -> None:
    """narration.plan_variants 的 schema 入参必须覆盖 API 实际读取的键。

    Router 不按 schema 校验 params（见 test_jobs_limit_constants_match_schema 注），
    前端 client 又是手写类型；promo_tasks/episode_ids/raw_options/evidence 曾长期
    只存在于实现里、协议文档仍停在最初四参且 additionalProperties:false。这里把
    「API 读取键集合 + 关键枚举/边界」与 schema 钉在一起，新增入参不补登记即红。
    """
    from dramaclip.engines.narration import promo_task as promo_task_rules

    method = _schema_method(repo_root / "protocol" / "schemas", "narration.plan_variants")
    params = method["params"]
    props = params["properties"]

    # 来源：api/narration.py 的 plan_variants 主体，以及 _promo_tasks_of /
    # _raw_options_of / _requested_episode_ids / angles.normalize_evidence_override。
    assert set(props) == {
        "project_id",
        "modes",
        "k",
        "exclude_plan_ids",
        "promo_tasks",
        "promo_task",
        "episode_ids",
        "raw_options",
        "evidence",
    }
    assert params["required"] == ["project_id", "modes"]

    assert props["promo_tasks"]["items"]["enum"] == list(promo_task_rules.TASK_IDS)
    assert props["episode_ids"]["type"] == ["array", "null"]

    raw_options = props["raw_options"]
    assert raw_options["additionalProperties"] is False
    assert set(raw_options["properties"]) == {
        "target_duration_s",
        "source_mode",
        "avoid_history",
    }
    assert raw_options["properties"]["source_mode"]["enum"] == ["auto", "cross", "single"]
    assert raw_options["properties"]["target_duration_s"]["minimum"] == 5
    assert raw_options["properties"]["target_duration_s"]["maximum"] == 1800

    evidence = props["evidence"]
    assert evidence["additionalProperties"] is False
    assert set(evidence["properties"]) == {"mode", "threshold", "min_quotes"}
    assert evidence["properties"]["mode"]["enum"] == ["strict", "loose", "warn"]


def test_notifier_payloads_match_declared_notifications(repo_root: Path) -> None:
    """通知面无运行时校验，渲染层拿到什么全凭约定：实际发出的字段必须都在 protocol 声明里。

    字段悄悄多出来（如 log.append 的 job_id），protocol 追不上的话第三方案例里就是永久黑户。
    """
    from dramaclip.transport.notify import Notifier

    common = repo_root / "protocol" / "schemas" / "common.json"
    data = json.loads(common.read_text(encoding="utf-8"))
    declared = {
        str(item["name"]): {str(key).rstrip("?") for key in item["params"]}
        for item in data["x-notifications"]
    }
    sent: list[dict[str, Any]] = []
    notifier = Notifier(sent.append)
    notifier.progress("job-1", 10.0, "跑起来了", detail={"step": 1})
    notifier.log("info", "第一段解说已配音", job_id="job-1")
    notifier.model_download("model-1", 42.0, speed="3MB/s", eta="00:10")
    notifier.model_download("model-1", 0.0, status="failed", message="网络超时——稍后重试")
    notifier.sizes_ready()
    notifier.job_changed({"id": "job-1", "type": "analysis", "status": "running", "progress": 10.0})
    notifier.jobs_cleared(3)
    notifier.production_chain_changed({"id": "chain-1", "status": "waiting_human"})

    assert {str(item["method"]) for item in sent} == set(declared), (
        "声明的通知与实际发出的不是一套"
    )
    for item in sent:
        name = str(item["method"])
        extra = set(item["params"]) - declared[name]
        assert extra == set(), f"{name} 发出了 protocol 未声明的字段：{extra}"


def _emitted_notification_names(notify_py: Path) -> set[str]:
    """AST 抓 Notifier 里全部 ``self._emit("<字面量>")``——手写样本漏一个就假绿
    （P1-10 实锤：models.sizes_ready 实发实销却不在 schema，测试只发旧三种）。"""
    tree = ast.parse(notify_py.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_emit"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            names.add(str(node.args[0].value))
    return names


def test_notifier_emits_exactly_the_declared_notifications(repo_root: Path) -> None:
    """三向契约：notify.py 实发的通知 == schema 声明 == TS NOTIFICATION_NAMES。

    这条是 P1-10 的根修：上一条 payload 测试只发手写样本，新增通知忘了登记
    schema 时它照样绿——契约文档从此自动跟随实现，漏登记直接红。
    """
    schema_dir = repo_root / "protocol" / "schemas"
    data = json.loads((schema_dir / "common.json").read_text(encoding="utf-8"))
    declared = {str(item["name"]) for item in data["x-notifications"]}
    emitted = _emitted_notification_names(
        repo_root / "service" / "dramaclip" / "transport" / "notify.py"
    )
    assert emitted == declared, (
        f"实发与声明不是一套：实发多 {sorted(emitted - declared)}，"
        f"声明多 {sorted(declared - emitted)}"
    )
    ts = (repo_root / "protocol" / "ts" / "index.ts").read_text(encoding="utf-8")
    block = re.search(r"NOTIFICATION_NAMES = \[(.*?)\] as const", ts, re.DOTALL)
    assert block is not None, "TS NOTIFICATION_NAMES 未找到"
    ts_names = set(re.findall(r"'([a-z_.]+)'", block.group(1)))
    assert ts_names == declared, (
        f"TS 与 schema 不是一套：TS 多 {sorted(ts_names - declared)}，"
        f"schema 多 {sorted(declared - ts_names)}"
    )


def _ts_interface_keys(ts_source: str, name: str) -> set[str]:
    """TS 接口的全部键（含 extends 继承来的）——与 schema 的 allOf 并集同口径。"""
    match = re.search(rf"export interface {name}\b([^{{]*)\{{(.*?)\n\}}", ts_source, re.S)
    assert match is not None, f"protocol/ts/index.ts 里找不到 interface {name}"
    keys = set(re.findall(r"readonly (\w+)\??:", match.group(2)))
    parent = re.search(r"extends (\w+)", match.group(1))
    if parent is not None:
        keys |= _ts_interface_keys(ts_source, parent.group(1))
    return keys


def _model_name(declaration: dict[str, Any]) -> str | None:
    """属性声明 → 模型名：``$ref`` 直取；可空（anyOf）取其中带 ``$ref`` 的那一支；基本类型 None。"""
    if "$ref" in declaration:
        return str(declaration["$ref"]).rsplit("/", 1)[-1]
    for branch in declaration.get("anyOf", []):
        if "$ref" in branch:
            return _model_name(branch)
    return None


def _declared_keys(models: dict[str, Any], name: str) -> set[str]:
    """模型声明的全部键；allOf 组合的取并集（基类 + 自带属性）。"""
    model = models[name]
    keys = set(model.get("properties", {}))
    for part in model.get("allOf", []):
        if "$ref" in part:
            keys |= _declared_keys(models, str(part["$ref"]).rsplit("/", 1)[-1])
        keys |= set(part.get("properties", {}))
    return keys


#: check_* 里不进 SelfCheck 成绩单的那些：键 -> 为什么（必须有消费方，不许挂空）。
#:
#: 只许减不许增：真接进 payload 了就必须从这里删（上面那条断言会当场红）。
_CHECKS_OUTSIDE_REPORT: dict[str, str] = {
    "audio_coverage": (
        "音轨覆盖片尾只做审计留痕（export_audit._audit_audio_coverage 出 warn + 账本），"
        "不进 selfcheck 成绩单；真机形态是侧链按旁白结束收尾把原声一起截断。"
    ),
}


def test_selfcheck_report_matches_schema_and_ts(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """成绩单契约三方对齐：服务端实际写出的键 = schema 声明 = TS 声明。

    x-models 没有运行时校验，也没有测试看守，三处于是各写各的（2026-11-24
    审查实锤：服务端 14 个顶层键、schema 7 个、TS 9 个）。TS 类型里没有的键
    渲染层就用不了——响度读数、开场质检早已写进库，却从来没上过屏。
    """
    from dramaclip.engines.exporter import loudness, selfcheck

    models = json.loads(
        (repo_root / "protocol" / "schemas" / "export.json").read_text(encoding="utf-8")
    )["x-models"]
    ts_source = (repo_root / "protocol" / "ts" / "index.ts").read_text(encoding="utf-8")

    # 跑一遍真实的 run（三处解码测量打桩），拿到服务端实际写出的成绩单
    measurement = loudness.LoudnessMeasurement(
        integrated_lufs=-14.6, true_peak_dbtp=-1.2, lra=8.4, threshold=-24.3, offset_lu=0.0
    )
    monkeypatch.setattr(loudness, "measure_integrated_lufs", lambda _p: measurement)
    monkeypatch.setattr(selfcheck, "measure_audio_video", lambda _v: (-20.0, 0.5))
    monkeypatch.setattr(selfcheck, "measure_opening_audio", lambda _v: -18.0)
    payload = selfcheck.run(
        tmp_path / "film.mp4", measured_s=60.0, has_audio=True, mode="raw_clip",
        budget_s=60.0, planned_segments=3, loudness_target=(-14.0, -1.5),
    )

    written = set(payload)
    declared = models["SelfCheck"]["properties"]
    assert written == set(declared), "schema 与写出的顶层键不一致"
    assert written == _ts_interface_keys(ts_source, "SelfCheck"), "TS 与写出的顶层键不一致"

    # 每个带模型的键：schema 模型名 == TS 接口名且键集合相等；实际写出的检查项键都在声明里
    for key, declaration in declared.items():
        name = _model_name(declaration)
        if name is None:  # version / checked_at / dedup_jitter：基本类型，没有模型
            continue
        schema_keys = _declared_keys(models, name)
        assert schema_keys == _ts_interface_keys(ts_source, name), f"{name}: schema 与 TS 不一致"
        item = payload[key]
        if isinstance(item, dict):
            extra = set(item) - schema_keys
            assert not extra, f"{key} 写出的键 {name} 没声明：{sorted(extra)}"

    # 只在部分分支才出现的度量键（收尾被拦腰、音画同步有样本）静态兜住：
    # 每个 check_* 直接返回的字典键都得在它那一项的模型里
    source = Path(selfcheck.__file__).read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if not (isinstance(node, ast.FunctionDef) and node.name.startswith("check_")):
            continue
        returned = {
            key.value
            for ret in ast.walk(node)
            if isinstance(ret, ast.Return) and isinstance(ret.value, ast.Dict)
            for key in ret.value.keys
            if isinstance(key, ast.Constant)
        }
        item_key = node.name.removeprefix("check_")
        if item_key in _CHECKS_OUTSIDE_REPORT:
            # 这类检查只服务成片审计留痕，不进 selfcheck 成绩单（2026-12-09 实况：
            # check_audio_coverage 由 export_audit._audit_audio_coverage 单独消费）。
            # 一旦有人把它接进 run() 的 payload，下面那条 stale 断言会逼着销账。
            assert item_key not in declared, (
                f"{item_key} 已进 SelfCheck 成绩单，请从 _CHECKS_OUTSIDE_REPORT 删除"
            )
            continue
        name = _model_name(declared[item_key])
        assert name is not None
        missing = returned - _declared_keys(models, name)
        assert not missing, f"{node.name} 写出的键 {name} 没声明：{sorted(missing)}"
