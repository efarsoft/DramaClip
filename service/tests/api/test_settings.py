"""api.settings：get/update（未知键拒绝、写后原地 reload）。"""

from __future__ import annotations

import ast
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from dramaclip.api import settings as settings_api
from dramaclip.infra import config
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.rpc import Router, RpcRequest


class Harness:
    def __init__(self, conn: sqlite3.Connection, settings: dict[str, str]) -> None:
        from types import SimpleNamespace

        self.context = SimpleNamespace(conn=conn, settings=settings)
        self.router = Router()
        settings_api.register(self.router, self.context)  # type: ignore[arg-type]

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        return self.router.dispatch(RpcRequest(id=method, method=method, params=params)).result


def test_update_rejects_unknown_key(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    response = harness.router.dispatch(
        RpcRequest(id=1, method="settings.update", params={"values": {"nope.key": "1"}})
    )
    assert response.error is not None and response.error.code == -32001


def test_export_output_dir_must_be_absolute(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="settings.update",
            params={"values": {"export.output_dir": "relative/outputs"}},
        )
    )
    assert response.error is not None and response.error.code == -32002
    assert "绝对路径" in response.error.message


def test_export_output_dir_rejects_existing_file(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    blocker = tmp_path / "not-a-dir.txt"
    blocker.write_text("x", encoding="utf-8")
    harness = Harness(memory_db, {})
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="settings.update",
            params={"values": {"export.output_dir": str(blocker)}},
        )
    )
    assert response.error is not None and response.error.code == -32002
    assert "不是文件夹" in response.error.message


def test_export_output_dir_accepts_absolute_nonexistent_dir(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    target = tmp_path / "future" / "exports"
    harness = Harness(memory_db, {})
    result = harness.rpc(
        "settings.update", {"values": {"export.output_dir": str(target)}}
    )
    assert result["ok"] is True
    assert harness.context.settings["export.output_dir"] == str(target)  # type: ignore[attr-defined]


def test_update_writes_through_to_the_live_snapshot(
    memory_db: sqlite3.Connection,
) -> None:
    """写库之后内存快照必须同步——LLM 端点等热生效靠的就是这一步。"""
    settings = {"llm.base_url": ""}
    harness = Harness(memory_db, settings)

    result = harness.rpc(
        "settings.update", {"values": {"llm.base_url": "https://new.example/v1"}}
    )

    assert result == {"ok": True, "updated": 1}
    assert harness.rpc("settings.get", {})["llm.base_url"] == "https://new.example/v1"


def test_get_replaces_secret_values_with_the_sentinel(memory_db: sqlite3.Connection) -> None:
    """密钥类键（*.api_key / *.token）出参只给替位；空值不涂掩码，UI 仍是干净的空框。"""
    harness = Harness(
        memory_db,
        {
            "llm.api_key": "sk-real-secret",
            "agent_gateway.token": "tok-real",
            "asr.api_key": "",
            "llm.base_url": "https://api.example/v1",
        },
    )
    projected = harness.rpc("settings.get", {})

    assert projected["llm.api_key"] == settings_api.MASK_SENTINEL
    assert projected["agent_gateway.token"] == settings_api.MASK_SENTINEL
    assert projected["asr.api_key"] == ""
    assert projected["llm.base_url"] == "https://api.example/v1"
    assert "sk-real-secret" not in json.dumps(projected)
    # 脱敏是投影不是改写：内存快照仍持真值，消费方（LLM/TTS 客户端）照常可用
    assert harness.context.settings["llm.api_key"] == "sk-real-secret"  # type: ignore[attr-defined]


def test_update_rejects_direct_engine_secret_write(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {"llm.api_key": "sk-current"})
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="settings.update",
            params={"values": {"llm.api_key": "sk-direct-write"}},
        )
    )
    assert response.error is not None
    assert response.error.code == -32002
    assert "引擎中心" in response.error.message
    assert harness.context.settings["llm.api_key"] == "sk-current"  # type: ignore[attr-defined]


def test_update_treats_the_sentinel_as_keep_current(
    memory_db: sqlite3.Connection,
) -> None:
    """UI 把掩码原样送回 = 保持库中现值；计数只算真写下的键，避免「改了什么」虚报。"""
    harness = Harness(memory_db, {"llm.api_key": "sk-real-secret", "llm.model": "old"})
    settings_repo.set_value(memory_db, "llm.api_key", "sk-real-secret")

    result = harness.rpc(
        "settings.update",
        {"values": {"llm.api_key": settings_api.MASK_SENTINEL, "llm.model": "qwen-max"}},
    )

    assert result == {"ok": True, "updated": 1}
    assert settings_repo.get_all(memory_db)["llm.api_key"] == "sk-real-secret"
    assert harness.context.settings["llm.api_key"] == "sk-real-secret"  # type: ignore[attr-defined]


# ── 设置键治理：登记的键才有人能设，密钥类一律不得明文出仓 ──────────────

# 三类设置键的登记面都在 config：全局用户键（DEFAULTS）、系统键（SYSTEM_SETTING_KEYS）、
# 项目级键（PROJECT_SETTING_KEYS）与提示词/brief 覆盖键（prompt.* / brief.*）。
# `tts.voice` 是引擎分键之前的全局旧键，只读不写，归 LEGACY_SETTING_KEYS。
_SETTINGS_NAMES = frozenset({"settings", "_settings", "context_settings", "ctx_settings"})
_SETTING_KEY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_.]+$")


def _package_root() -> Path:
    """`dramaclip/` 包根（config.py 在 infra 下，往上两层）。"""
    return Path(config.__file__).resolve().parent.parent


def _module_constants(tree: ast.Module) -> dict[str, str]:
    """模块级字符串常量（键常量与导入别名都算）。"""
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        out[target.id] = node.value.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            out[node.target.id] = node.value.value
    return out


def _imported_constants(root: Path) -> dict[str, dict[str, str]]:
    """模块路径 → {导入名: 被导入常量名}（只认 from X import Y [as Z]）。"""
    out: dict[str, dict[str, str]] = {}
    for source in root.rglob("*.py"):
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        mapping: dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    mapping[alias.asname or alias.name] = f"{node.module}:{alias.name}"
        out[str(source)] = mapping
    return out


def _resolve_constant(
    name: str,
    module: str,
    consts: dict[str, dict[str, str]],
    imports: dict[str, dict[str, str]],
    root: Path,
    depth: int = 0,
) -> str | None:
    if name in consts.get(module, {}):
        return consts[module][name]
    target = imports.get(module, {}).get(name)
    if target is None or depth > 3:
        return None
    mod, orig = target.split(":", 1)
    parts = mod.split(".")
    for candidate in (
        root / ("/".join(parts) + ".py"),
        root / "/".join(parts) / "__init__.py",
    ):
        if str(candidate) in consts:
            return _resolve_constant(
                orig, str(candidate), consts, imports, root, depth + 1
            )
    return None


def _settings_key_reads(root: Path) -> list[tuple[str, int, str]]:
    """AST 扫全部 `settings.get(key)` / `settings[key]`：字面量与模块常量都收。

    旧正则只认字面量，常量式读取（`mode_meta.SETTINGS_KEY` 等）全在盲区里；
    AST 版把常量（含跨模块导入）解析回字符串，再对三分类登记面检查。
    """
    sources = sorted(root.rglob("*.py"))
    consts = {
        str(path): _module_constants(ast.parse(path.read_text(encoding="utf-8")))
        for path in sources
    }
    imports = _imported_constants(root)
    hits: list[tuple[str, int, str]] = []
    for path in sources:
        module = str(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            key: str | None = None
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in _SETTINGS_NAMES
                and node.args
            ):
                arg = node.args[0]
            elif (
                isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Name)
                and node.value.id in _SETTINGS_NAMES
            ):
                arg = node.slice
            else:
                continue
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                key = arg.value
            elif isinstance(arg, ast.Name):
                key = _resolve_constant(arg.id, module, consts, imports, root)
            if key and _SETTING_KEY_RE.match(key):
                hits.append((str(path.relative_to(root)), node.lineno, key))
    return hits


def test_every_settings_key_read_in_code_is_registered() -> None:
    """代码里读的键必须落在三分类登记面（用户键 / 系统键 / 项目级键 / 提示词键）。

    没登记的键有三重后果，每一条本仓都真中过：`settings.update` 按未知键拒绝，
    界面上永远写不进（`llm.timeout_s` 2026-10-06 起就是死的）；出参脱敏的判据按登记
    面走，`vision.cloud_api_key` 因此明文回显过；读它的代码只能靠猜默认值。
    常量式读取（跨模块导入的键常量）同样收进守卫——旧正则只看字面量。
    """
    root = _package_root()
    offenders = [
        f"{rel}:{lineno} {key}"
        for rel, lineno, key in _settings_key_reads(root)
        if not config.is_known_setting_key(key)
    ]
    assert offenders == [], (
        "读到未登记的设置键（先归入 config 三分类，否则界面设不了、脱敏也罩不住）："
        + "; ".join(offenders)
    )


def test_setting_key_categories_are_disjoint() -> None:
    """三分类互不重叠，且只有用户键可经 settings.update 写入。"""
    user = set(config.DEFAULTS)
    system = set(config.SYSTEM_SETTING_KEYS)
    project = set(config.PROJECT_SETTING_KEYS)
    legacy = set(config.LEGACY_SETTING_KEYS)
    assert not (user & system) and not (user & project) and not (user & legacy)
    assert not (system & project) and not (system & legacy) and not (project & legacy)
    assert "publish.cta_id" in project and "asr.hotwords_extra" in project
    assert "modes.meta_json" in system
    assert config.is_known_setting_key("prompt.angles_system")
    assert not config.is_known_setting_key("not.a.real.key")


def test_no_registered_secret_key_escapes_the_mask(memory_db: sqlite3.Connection) -> None:
    """按**登记面**穷举密钥类键，逐个验脱敏——逐个点名写死就是漏键的成因。

    上一条 `test_get_replaces_secret_values_with_the_sentinel` 手工列了三个键，
    第四个（`vision.cloud_api_key`，image 域启用即镜像写入）就这么漏过去了。
    """
    secrets = [key for key in config.DEFAULTS if settings_api._is_secret(key)]
    assert "vision.cloud_api_key" in secrets, (
        "vision.cloud_api_key 必须仍被认作密钥（它就在 DEFAULTS 里，判据却按尾段认）"
    )
    harness = Harness(memory_db, {key: "sk-real-secret" for key in secrets})

    projected = harness.rpc("settings.get", {})

    leaked = [key for key in secrets if projected[key] != settings_api.MASK_SENTINEL]
    assert leaked == [], f"这些密钥类键原样出仓了：{leaked}"
    assert "sk-real-secret" not in json.dumps(projected)
