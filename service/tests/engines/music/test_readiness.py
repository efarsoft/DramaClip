"""配乐引擎的就绪判定：模型按资产登记表的布局落盘时，必须判「就绪」。

此前引擎自己手抄了一份文件判据，把 junction 目标与 placement 相对路径叠在了一起
（acestep-vae/vae/vae/config.json）——用户把三件套下对了，引擎仍永远报
「缺模型资产 vae」，本地配乐进不到生成那一步（2026-12-09 冻结包实测）。这里钉住：
就绪判据取自登记表、junction 目标确实罩得住登记的必需文件。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.music import engine as music_engine
from dramaclip.infra.model_manager import registry

# 文本编码器主权重在登记布局里的位置（就绪判定与缺件点名两处用）
_TEXT_ENCODER = Path("music/acestep-text-encoder/Qwen3-Embedding-0.6B/model.safetensors")
# 资产 id → 上游在 checkpoints 根下硬编码查找的目录名（junction 的链接名）
_ASSET_VIEWS = (
    ("acestep-v15", "acestep-v15-sft"),
    ("acestep-v15-vae", "vae"),
    ("acestep-text-encoder", "Qwen3-Embedding-0.6B"),
)


def _required(model_id: str) -> tuple[str, ...]:
    spec = next(item for item in registry.builtin_specs() if item.model_id == model_id)
    return registry.required_files(spec)


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> music_engine.AceStepEngine:
    """按登记表的 placement + 必需文件摆出三件套（空文件），运行时当作已装好。"""
    monkeypatch.setattr(music_engine, "_acestep_importable", lambda: False)
    monkeypatch.setattr(music_engine.music_runtime, "installed", lambda _data: True)
    models = tmp_path / "models"
    for model_id, _view in _ASSET_VIEWS:
        placement = next(s.placement for s in registry.builtin_specs() if s.model_id == model_id)
        for name in _required(model_id):
            target = models / placement / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"")
    return music_engine.AceStepEngine(models, data_dir=tmp_path)


def test_engine_is_ready_when_assets_sit_where_the_registry_puts_them(
    engine: music_engine.AceStepEngine,
) -> None:
    assert engine.is_available() == (True, "模型就绪")


def test_missing_asset_is_reported_with_its_real_relative_path(
    engine: music_engine.AceStepEngine,
) -> None:
    model = engine._models_dir / _TEXT_ENCODER
    model.unlink()

    available, reason = engine.is_available()

    assert available is False
    assert "ACE-Step 文本编码器" in reason
    assert "Qwen3-Embedding-0.6B/model.safetensors" in reason, (
        "报的是缺的那个文件在登记布局里的真实路径"
    )
    assert "Qwen3-Embedding-0.6B/Qwen3-Embedding-0.6B" not in reason, "目录名不许叠两层"


def test_each_missing_asset_is_named_in_turn(
    engine: music_engine.AceStepEngine,
) -> None:
    """三件套逐个抽走，报错点名对应那一件——引擎页据此提示先下什么。"""
    places = {
        "acestep-v15-sft": Path("music/acestep-v15-sft/model.safetensors"),
        "vae": Path("music/acestep-vae/vae/config.json"),
        "ACE-Step 文本编码器": _TEXT_ENCODER,
    }
    for label, rel in places.items():
        victim = engine._models_dir / rel
        victim.unlink()
        available, reason = engine.is_available()
        assert available is False, rel
        assert label in reason, reason
        victim.write_bytes(b"")


def test_every_required_asset_is_registered_with_files_to_check() -> None:
    """引擎要求的每一件都得在登记表里、且登记了必需文件——否则就绪判定会永真。"""
    specs = {spec.model_id: spec for spec in registry.builtin_specs()}
    for model_id, _view in music_engine._REQUIRED_ASSETS:
        assert model_id in specs, model_id
        assert registry.required_files(specs[model_id]), model_id


def test_junction_targets_contain_the_registered_files() -> None:
    """junction 把注册名指到模型目录；登记的必需文件必须落在那个目录里面。

    上游隔着链接读 <checkpoints>/<注册名>/…：目标罩不住文件，模型下齐了上游也读不到。
    """
    specs = {spec.model_id: spec for spec in registry.builtin_specs()}
    for model_id, view in _ASSET_VIEWS:
        placement = Path(specs[model_id].placement)
        target = Path(music_engine._VIEW[view])
        assert target.is_relative_to(placement), (model_id, view)
        for name in registry.required_files(specs[model_id]):
            assert (placement / name).is_relative_to(target), (
                f"{model_id} 的必需文件 {name} 不在 junction 目标 {target} 里"
            )
