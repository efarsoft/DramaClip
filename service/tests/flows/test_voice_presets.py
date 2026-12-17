"""内置音色卡（0.2.8 A-M4）：清单完整性、上架幂等、样本缺失与不覆盖用户改动。

清单是「出厂给了哪些嗓子」的唯一真相，样本是「本地为真源」的凭据；这两条
任何一条破了，内置卡就不再是「换机器不变声」的担保，而只是十行数据。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.flows import voice_library, voice_presets
from dramaclip.infra.paths import resolve_resources_dir
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo
from dramaclip.transport.notify import Notifier

#: 随包的清单与样本在**应用资源根**（repo 根 `resources/`，与 ffmpeg、字体同级）。
REAL_RESOURCES = resolve_resources_dir()
REAL_SEEDS = REAL_RESOURCES / "voice-seeds"


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    logs: list[str] = []
    yield SimpleNamespace(
        conn=memory_db,
        settings={},
        notifier=Notifier(lambda event: logs.append(str(event.get("message") or event))),
        data_dir=tmp_path / "data",
        logs=logs,
    )


# --------------------------------------------------------------- 清单


def test_manifest_ships_eight_to_ten_cards() -> None:
    """首发 8–10 张（方案 §9）：少于 8 是没做完，多于 10 是没人耳过一遍。"""
    presets = voice_presets.load_manifest(REAL_RESOURCES)
    assert voice_presets.MIN_BUILTIN <= len(presets) <= voice_presets.MAX_BUILTIN


def test_manifest_has_no_cloud_preset() -> None:
    """方案 §8 第 12 条：内置卡清单里不许出现 preset.cloud。

    云端音色名由供应商说了算，而内置卡担保的是「出厂即稳定」——放进来就是
    拿供应商的下线公告赌用户的成片。
    """
    presets = voice_presets.load_manifest(REAL_RESOURCES)
    assert {preset.kind for preset in presets} == {"preset.local"}


def test_every_card_has_seed_source_and_license() -> None:
    """每张都要有样本 + 来路 + 许可：验收只卡这三件事，张数不硬凑。"""
    raw = json.loads((REAL_SEEDS / "manifest.json").read_text(encoding="utf-8"))
    license_info = raw["license"]
    assert license_info["model"] and license_info["license"] and license_info["url"]
    for preset in voice_presets.load_manifest(REAL_RESOURCES):
        seed = REAL_SEEDS / preset.seed
        assert seed.is_file(), f"{preset.id} 的样本不在盘：{preset.seed}"
        assert seed.stat().st_size < voice_library.MAX_IMPORT_BYTES
        qc = voice_library.qc_of(seed)
        assert qc["usable"] is True, f"{preset.id} 的样本自己过不了质检：{qc['reason']}"
        assert preset.mode in ("direct", "clone")


def test_manifest_rejects_bad_kind(tmp_path: Path) -> None:
    """坏清单整份报错，不许跳过坏条目装没事（跳过会长成「少了一张没人知道」）。"""
    base = tmp_path / "resources" / "voice-seeds"
    base.mkdir(parents=True)
    (base / "manifest.json").write_text(
        json.dumps(
            {
                "presets": [
                    {"id": "b1", "name": "n", "engine": "edge", "kind": "preset.cloud",
                     "voice": "zh-CN-X", "mode": "direct", "seed": "a.wav"},
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reference 或 preset.local"):
        voice_presets.load_manifest(tmp_path / "resources")


# --------------------------------------------------------------- 上架


def fake_seeds(tmp_path: Path, voices: tuple[str, ...]) -> Path:
    """造一份只有两张卡的迷你清单：拷真样本，路径与本机无关。"""
    root = tmp_path / "resources"
    base = root / "voice-seeds"
    base.mkdir(parents=True)
    items = []
    for voice in voices:
        source = REAL_SEEDS / f"{voice.replace('_', '')}.wav"
        shutil.copyfile(source, base / source.name)
        items.append(
            {
                "id": f"builtin-{voice.replace('_', '')}",
                "name": f"测试·{voice}",
                "engine": "audiocpp",
                "kind": "preset.local",
                "voice": voice,
                "mode": "direct",
                "gender": "female",
                "tags": ["测试"],
                "seed": source.name,
            }
        )
    (base / "manifest.json").write_text(
        json.dumps({"license": {"model": "Kokoro-82M-v1.1-zh", "license": "Apache-2.0"},
                    "presets": items}),
        encoding="utf-8",
    )
    return root


def test_seed_creates_cards_with_sample_and_note(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """上架一次：卡有了、样本落到 data/voices/<id>/sample.wav、来路与许可写得出来。"""
    root = fake_seeds(tmp_path, ("zf_036", "zm_034"))
    out = voice_presets.seed_builtins(ctx, root)
    assert out["created"] == 2
    rows = profiles_repo.list_all(ctx.conn)
    assert {row["source"] for row in rows} == {"builtin"}
    for row in rows:
        assert row["kind"] == "preset.local"
        assert (voice_library.sample_path(ctx.data_dir, row["id"]).is_file())
        assert row["fingerprint"]
        assert row["qc"]["usable"] is True
    note = voice_library.describe(ctx, rows[0])["origin_note"]
    assert "Apache-2.0" in note and "直用" in note


def test_seed_twice_creates_nothing(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """幂等：每次启动都会跑，第二遍不许长出新卡。"""
    root = fake_seeds(tmp_path, ("zf_036",))
    assert voice_presets.seed_builtins(ctx, root)["created"] == 1
    again = voice_presets.seed_builtins(ctx, root)
    assert again["created"] == 0
    assert again["skipped"] == ["builtin-zf036"]
    assert len(profiles_repo.list_all(ctx.conn)) == 1


def test_seed_keeps_user_rename_and_archive(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """用户改过名、归档过，重启不许被改回去：内置卡是赠品，不是每次覆盖的模板。"""
    root = fake_seeds(tmp_path, ("zf_036",))
    voice_presets.seed_builtins(ctx, root)
    profiles_repo.rename(ctx.conn, "builtin-zf036", name="我的播音腔")
    profiles_repo.archive(ctx.conn, "builtin-zf036")
    voice_presets.seed_builtins(ctx, root)
    row = profiles_repo.get(ctx.conn, "builtin-zf036")
    assert row is not None
    assert row["name"] == "我的播音腔"
    assert row["archived_at"] is not None


def test_missing_sample_skips_that_card_only(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """样本缺一条：只不上架那一条，其余照建，并写明缺哪个文件。"""
    root = fake_seeds(tmp_path, ("zf_036", "zm_034"))
    (root / "voice-seeds" / "zm034.wav").unlink()
    out = voice_presets.seed_builtins(ctx, root)
    assert out["created"] == 1
    assert out["missing"] == ["zm034.wav"]
    assert any("缺样本" in line for line in ctx.logs)


def test_builtin_fingerprint_reuses_on_import(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """把同一段样本再导入：内容摘要相同 → 复用内置卡，不长第二张。"""
    root = fake_seeds(tmp_path, ("zf_036",))
    voice_presets.seed_builtins(ctx, root)
    sample = REAL_SEEDS / "zf036.wav"
    result = voice_library.import_reference(
        ctx, name="我又传了一遍", source_file=sample, engine="audiocpp"
    )
    assert result["reused"] is True
    assert result["profile"]["id"] == "builtin-zf036"


def test_bootstrap_survives_broken_manifest(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """清单坏了只留 warn，不挡启动：分析、出片与音色库无关。"""
    root = tmp_path / "resources"
    (root / "voice-seeds").mkdir(parents=True)
    (root / "voice-seeds" / "manifest.json").write_text("{ 坏 json", encoding="utf-8")
    out = voice_presets.bootstrap(ctx, root)
    assert out["builtin"] == 0
    assert any("没上架" in line for line in ctx.logs)
