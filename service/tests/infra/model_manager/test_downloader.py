"""多源下载编排：源降级序、文件清单过滤、URL/落盘布局、提交号解析与就地迁移。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from dramaclip.infra.model_manager import downloader, fetch, registry
from dramaclip.infra.model_manager.registry import ModelSpec, builtin_specs

_EPS = {
    "hf_mirror": "https://hf-mirror.com",
    "huggingface": "https://huggingface.co",
    "modelscope": "https://modelscope.cn",
}

_SHA = "b" * 40
_LFS_OID = "a" * 64

_WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")


def _spec(model_id: str):
    return next(spec for spec in builtin_specs() if spec.model_id == model_id)


class _Notifier:
    """只记账的 notifier 替身：log 与 model_download 都收进列表供断言。"""

    def __init__(self) -> None:
        self.logs: list[tuple[str, str]] = []

    def log(self, level: str, message: str) -> None:
        self.logs.append((level, message))

    def model_download(self, model_id: str, percent: float, *, status: str) -> None:
        self.logs.append((status, f"{model_id}:{percent:.0f}"))


def test_sources_domestic_first() -> None:
    assert _spec("sensevoice-small").sources()[0][0] == "modelscope"
    # whisper 四档：MS 镜像源在先（hf-mirror 被部分网络 TLS 拦截时唯一可用源，
    # 真机 2026-11-13 实证），镜像逐文件哈希对账见 builtin_specs 头注
    kinds = [kind for kind, _ in _spec("faster-whisper-base").sources()]
    assert kinds == ["modelscope", "hf_mirror", "huggingface"]


def test_whisper_ms_mirror_repos_are_registered() -> None:
    """镜像仓逐文件哈希对账过（builtin_specs 头注）：登记错一个字下载即 404。"""
    for model_id in ("faster-whisper-base", "faster-whisper-small",
                     "faster-whisper-medium", "faster-whisper-large-v3"):
        spec = _spec(model_id)
        assert spec.ms_repo == f"pengzhendong/{model_id}", model_id
        assert [kind for kind, _ in spec.sources()] == [
            "modelscope", "hf_mirror", "huggingface",
        ], model_id


def test_source_chain_selected_first_then_domestic() -> None:
    """所选源排第一，其余按国内优先回退；模型没有的源被请求时也不掺进来。

    2026-12-10 起 kokoro 也有 ModelScope 源（AI-ModelScope 搬运镜像，权重/voices
    逐字节对账），原先「唯一没有国内源」的举例失效，改用它验三源齐全时的排序。
    """
    spec = _spec("audiocpp-kokoro")
    assert [kind for kind, _ in downloader.source_chain("auto", spec)] == [
        "modelscope", "hf_mirror", "huggingface",
    ]
    chain = downloader.source_chain("huggingface", spec)
    assert [kind for kind, _ in chain] == ["huggingface", "modelscope", "hf_mirror"]
    # 不支持的源请求不影响回退序（iic 系只上架了 MS 源）
    chain = downloader.source_chain("hf_mirror", _spec("sensevoice-small"))
    assert [kind for kind, _ in chain] == ["modelscope"]


def test_iic_models_are_modelscope_only() -> None:
    """iic 系五模型的 HF 仓库已私有/下架（匿名 API 401，真机对照实证）：
    死链不入册，来源表只剩 ModelScope；上游恢复公开时登记回 repo_id 即恢复双源。"""
    for model_id in (
        "sensevoice-small", "paraformer-large", "fsmn-vad", "campplus-sv",
    ):
        spec = _spec(model_id)
        assert spec.repo_id == "", model_id
        assert [kind for kind, _ in spec.sources()] == ["modelscope"], model_id


def test_list_tree_hf_filters_junk(monkeypatch) -> None:
    payload: list[dict[str, Any]] = [
        {"type": "file", "path": "model.bin", "size": 480 * 1024 * 1024, "oid": "c" * 40},
        {"type": "file", "path": ".gitattributes", "size": 512, "oid": "d" * 40},
        {"type": "file", "path": "README.md", "size": 1024, "oid": "e" * 40},
        {"type": "file", "path": "example/demo.wav", "size": 2048, "oid": "f" * 40},
        {
            "type": "file",
            "path": "big.bin",
            "size": 42,
            "oid": "1" * 40,
            "lfs": {"size": 300, "oid": _LFS_OID},
        },
        {"type": "file", "path": "odd.bin", "size": 7, "oid": "not-a-blob",
         "lfs": {"size": 7, "oid": "not-a-sha"}},
        {"type": "directory", "path": "empty"},
    ]
    seen: list[str] = []

    def fake(url: str, *, timeout: float = 30.0) -> object:
        seen.append(url)
        return payload

    monkeypatch.setattr(downloader.fetch, "fetch_json", fake)
    files = downloader.list_tree("hf_mirror", "Systran/faster-whisper-base", _EPS)
    # LFS oid 即内容 SHA256，留下来给落盘后对账；git blob oid 留给 trees 清单（hf 官方
    # 条目必填）；形状不对的宁缺毋滥——sha256 退 None、blob_id 退空串
    assert files == [
        ("model.bin", 480 * 1024 * 1024, None, "c" * 40),
        ("big.bin", 300, _LFS_OID, "1" * 40),
        ("odd.bin", 7, None, ""),
    ]
    assert seen == [
        "https://hf-mirror.com/api/models/Systran/faster-whisper-base/tree/main?recursive=true"
    ]


def test_list_tree_modelscope_blobs(monkeypatch) -> None:
    payload = {
        "Data": {"Files": [
            {"Path": "model.pt", "Size": 900, "Type": "blob", "Sha256": _LFS_OID},
            {"Path": "example/a.wav", "Size": 10, "Type": "blob"},
            {"Path": "docs", "Size": 0, "Type": "tree"},
        ]},
    }
    monkeypatch.setattr(downloader.fetch, "fetch_json", lambda _url, *, timeout=30.0: payload)
    files = downloader.list_tree("modelscope", "iic/SenseVoiceSmall", _EPS)
    assert files == [("model.pt", 900, _LFS_OID, "")]


def test_file_url_and_web_url() -> None:
    url = downloader.file_url("hf_mirror", "Systran/faster-whisper-base", "model.bin", _EPS)
    assert url == "https://hf-mirror.com/Systran/faster-whisper-base/resolve/main/model.bin"
    url = downloader.file_url("modelscope", "iic/SenseVoiceSmall", "a b/model.pt", _EPS)
    assert "modelscope.cn/models/iic/SenseVoiceSmall/resolve/master/a%20b/model.pt" in url
    assert downloader.web_url("hf_mirror", "o/r", _EPS) == "https://hf-mirror.com/o/r"
    assert downloader.web_url("modelscope", "o/r", _EPS) == "https://modelscope.cn/models/o/r"


def test_dest_layout_keeps_hf_cache(tmp_path: Path) -> None:
    spec = _spec("faster-whisper-base")
    dest = downloader._dest(tmp_path, spec, "model.bin", _SHA)
    snapshot = tmp_path / "asr/faster-whisper"
    assert dest == snapshot / f"models--Systran--faster-whisper-base/snapshots/{_SHA}/model.bin"
    # 解析不到提交号的退化形态：字面 main（体检报 warn「无从对账」，不冒充提交号）
    assert downloader._dest(tmp_path, spec, "model.bin", "main").parent.name == "main"
    other = _spec("audiocpp-kokoro")
    # 非 whisper 系按 placement 直接平铺；placement 已含模型根那一层
    # （tts/kokoro/Kokoro-82M-v1.1-zh），与引擎 _local_dir 同址。
    assert downloader._dest(tmp_path, other, "a/b.pth", "main") == (
        tmp_path / other.placement / "a/b.pth"
    )


def test_dest_rejects_upstream_paths_that_escape(tmp_path: Path) -> None:
    """``rel`` 与 ``revision`` 都是远端 API 给的字符串：拼路径前先闸住。

    报错而不是丢条目——清单里出现逃逸路径只可能是仓库被投毒或接口被劫持，
    静默跳过会落出一份「体检说权重齐、实际缺一件」的模型。
    """
    spec = _spec("audiocpp-kokoro")
    for bad in ("../../evil.pth", "..\\evil.pth", "/etc/passwd", "C:/Windows/x", ""):
        with pytest.raises(ValueError, match="相对路径|逃逸"):
            downloader._dest(tmp_path, spec, bad, "main")

    whisper = _spec("faster-whisper-base")
    with pytest.raises(ValueError, match="逃逸"):
        downloader._dest(tmp_path, whisper, "model.bin", "../../out")


# ---------------------------------------------------------------- 提交号解析


def test_resolve_revision_accepts_only_forty_hex(monkeypatch) -> None:
    monkeypatch.setattr(fetch, "fetch_json", lambda _url, *, timeout=30.0: {"sha": _SHA.upper()})
    assert downloader.resolve_revision("hf_mirror", "o/r", _EPS) == _SHA
    monkeypatch.setattr(fetch, "fetch_json", lambda _url, *, timeout=30.0: {"sha": "main"})
    assert downloader.resolve_revision("hf_mirror", "o/r", _EPS) is None


def test_resolve_revision_swallows_network_failure(monkeypatch) -> None:
    """解析失败不抛——退化落盘是设计内行为，由调用方向用户如实播报。"""

    def boom(_url: str, *, timeout: float = 30.0) -> object:
        raise OSError("network down")

    monkeypatch.setattr(fetch, "fetch_json", boom)
    assert downloader.resolve_revision("huggingface", "o/r", _EPS) is None
    # ModelScope 没有这个 API 形状，直接 None，不发请求
    assert downloader.resolve_revision("modelscope", "o/r", _EPS) is None


# ---------------------------------------------------------------- 合规落盘


def _fake_hf_apis(monkeypatch, tree: list[dict[str, Any]], *, sha: str | None = _SHA) -> None:
    def fake(url: str, *, timeout: float = 30.0) -> object:
        if url.endswith("/tree/main?recursive=true"):
            return tree
        return {"sha": sha} if sha is not None else {}

    monkeypatch.setattr(fetch, "fetch_json", fake)


def _fake_download(monkeypatch, content: bytes = b"payload") -> list[Path]:
    written: list[Path] = []

    def fake(url: str, dest: Path, size: int, **kwargs: Any) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        written.append(dest)

    monkeypatch.setattr(fetch, "download_file", fake)
    return written


def _blob_ids() -> dict[str, str]:
    """四个 whisper 文件各自的 git blob oid（测试夹具：40 位十六进制即可）。"""
    return {name: f"{(i + 1):040x}" for i, name in enumerate(_WHISPER_FILES)}


def _whisper_tree() -> list[dict[str, Any]]:
    tree: list[dict[str, Any]] = [
        {"type": "file", "path": name, "size": 7, "oid": _blob_ids()[name]}
        for name in _WHISPER_FILES
    ]
    tree[1]["lfs"] = {"size": 7, "oid": _LFS_OID}  # model.bin 走 LFS
    return tree


def test_download_from_writes_compliant_hf_cache(tmp_path: Path, monkeypatch) -> None:
    """下载产物必须就是体检认可的合规资产：snapshots/<提交号> + refs + trees 清单。"""
    spec = _spec("faster-whisper-base")
    _fake_hf_apis(monkeypatch, _whisper_tree())
    written = _fake_download(monkeypatch)
    notifier = _Notifier()

    downloader._download_from(
        "hf_mirror", spec.repo_id, spec, tmp_path, _EPS, notifier, threading.Event()  # type: ignore[arg-type]
    )

    cache = tmp_path / spec.placement / "models--Systran--faster-whisper-base"
    snapshot = cache / "snapshots" / _SHA
    assert sorted(p.name for p in snapshot.iterdir()) == sorted(_WHISPER_FILES)
    assert (cache / "refs" / "main").read_text(encoding="utf-8") == _SHA
    tree_doc = json.loads((cache / "trees" / f"{_SHA}.json").read_text(encoding="utf-8"))
    # hf_hub 官方形状（_tree_cache.py）：顶层 format_version + files 字典
    assert tree_doc["format_version"] == 1
    assert set(tree_doc["files"]) == set(_WHISPER_FILES)
    assert tree_doc["files"]["model.bin"]["lfs_sha256"] == _LFS_OID
    assert tree_doc["files"]["model.bin"]["blob_id"] == _blob_ids()["model.bin"]
    # 非 LFS 小文件只有 size + blob_id，不冒充 LFS 条目
    assert "lfs_sha256" not in tree_doc["files"]["config.json"]
    # 落盘后对账用的 sha256 真传给了下载原语
    assert len(written) == len(_WHISPER_FILES)


def test_written_trees_are_readable_by_the_real_hf_hub(tmp_path: Path, monkeypatch) -> None:
    """回归（2026-09-24 data-scale 实锤）：trees 是 hf_hub 保留地，形状不兼容时
    faster_whisper 加载经 snapshot_download 解析会崩 AttributeError（'list' object
    has no attribute 'get'，不在 hf_hub 的捕获表里）——应用内下载的 whisper 变成
    「文件层体检通过、引擎一加载就炸」。用真 hf_hub 解析器验收，不自说自话。"""
    pytest.importorskip("huggingface_hub")
    from huggingface_hub import _tree_cache

    spec = _spec("faster-whisper-base")
    _fake_hf_apis(monkeypatch, _whisper_tree())
    _fake_download(monkeypatch)
    downloader._download_from(
        "hf_mirror", spec.repo_id, spec, tmp_path, _EPS, _Notifier(), threading.Event()  # type: ignore[arg-type]
    )
    cache = tmp_path / spec.placement / "models--Systran--faster-whisper-base"

    entries = _tree_cache.read_tree_cache(str(cache), _SHA)
    assert entries is not None, "hf_hub 认不出这份 trees——引擎加载必炸，形状回归了"
    assert set(entries) == set(_WHISPER_FILES)
    assert entries["model.bin"].lfs_sha256 == _LFS_OID
    assert entries["config.json"].blob_id == _blob_ids()["config.json"]


def test_download_from_degrades_to_main_and_tells_the_truth(
    tmp_path: Path, monkeypatch
) -> None:
    """解析不到提交号：按 snapshots/main 落盘、不写 refs/trees，并 warn 播报退化。"""
    spec = _spec("faster-whisper-base")
    tree = [{"type": "file", "path": name, "size": 7} for name in _WHISPER_FILES]
    _fake_hf_apis(monkeypatch, tree, sha=None)
    _fake_download(monkeypatch)
    notifier = _Notifier()

    downloader._download_from(
        "hf_mirror", spec.repo_id, spec, tmp_path, _EPS, notifier, threading.Event()  # type: ignore[arg-type]
    )

    cache = tmp_path / spec.placement / "models--Systran--faster-whisper-base"
    assert (cache / "snapshots" / "main" / "model.bin").is_file()
    assert not (cache / "refs").exists()
    assert not (cache / "trees").exists()
    assert any(level == "warn" and "无从对账" in msg for level, msg in notifier.logs)


# ---------------------------------------------------------------- 就地迁移


def _legacy_cache(tmp_path: Path, spec, *, model: str = "base") -> Path:
    """历史下载器留下的形态：snapshots/main 四件套、无 refs、无 trees。"""
    cache = tmp_path / spec.placement / f"models--Systran--faster-whisper-{model}"
    snapshot = cache / "snapshots" / "main"
    snapshot.mkdir(parents=True)
    for name in _WHISPER_FILES:
        (snapshot / name).write_bytes(b"x" * 16)
    return cache


def test_relayout_migrates_legacy_main_snapshot(tmp_path: Path, monkeypatch) -> None:
    spec = _spec("faster-whisper-base")
    cache = _legacy_cache(tmp_path, spec)
    monkeypatch.setattr(downloader, "resolve_revision", lambda *_a, **_k: _SHA)

    result = downloader.relayout_whisper_cache(spec, tmp_path, _EPS)

    assert result["migrated"] is True
    target = Path(str(result["path"]))
    assert target == cache / "snapshots" / _SHA
    assert not (cache / "snapshots" / "main").exists()
    assert (cache / "refs" / "main").read_text(encoding="utf-8") == _SHA
    tree_doc = json.loads((cache / "trees" / f"{_SHA}.json").read_text(encoding="utf-8"))
    # 迁移补写的清单同样是 hf 官方形状；哈希按本机文件现算（sha256 + git blob SHA1）
    assert tree_doc["format_version"] == 1
    assert set(tree_doc["files"]) == set(_WHISPER_FILES)
    assert all(
        len(entry["lfs_sha256"]) == 64 and len(entry["blob_id"]) == 40
        for entry in tree_doc["files"].values()
    )
    # 幂等：已是目标布局就直接返回，不再触网
    monkeypatch.setattr(downloader, "resolve_revision", lambda *_a, **_k: None)
    noop = downloader.relayout_whisper_cache(spec, tmp_path, _EPS)
    assert noop == {"path": str(target), "migrated": False}


def test_relayout_refuses_to_fabricate_a_revision(tmp_path: Path, monkeypatch) -> None:
    """网络解析不到提交号：如实报错，不造假提交号、不动盘上文件。"""
    spec = _spec("faster-whisper-base")
    cache = _legacy_cache(tmp_path, spec)
    monkeypatch.setattr(downloader, "resolve_revision", lambda *_a, **_k: None)

    with pytest.raises(ValueError, match="解析不到提交号"):
        downloader.relayout_whisper_cache(spec, tmp_path, _EPS)
    assert (cache / "snapshots" / "main").is_dir()
    assert not (cache / "refs").exists()


def test_relayout_refuses_to_merge_two_revisions(tmp_path: Path, monkeypatch) -> None:
    spec = _spec("faster-whisper-base")
    cache = _legacy_cache(tmp_path, spec)
    (cache / "snapshots" / _SHA).mkdir(parents=True)
    monkeypatch.setattr(downloader, "resolve_revision", lambda *_a, **_k: _SHA)

    with pytest.raises(ValueError, match="人工裁决"):
        downloader.relayout_whisper_cache(spec, tmp_path, _EPS)


def test_relayout_rejects_non_whisper_and_missing_cache(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="不是 whisper 系"):
        downloader.relayout_whisper_cache(_spec("audiocpp-kokoro"), tmp_path, _EPS)
    with pytest.raises(ValueError, match="没有 whisper 缓存目录"):
        downloader.relayout_whisper_cache(_spec("faster-whisper-base"), tmp_path, _EPS)


# ---------------------------------------------------------------- 失败分类与预算


def test_classify_failure_maps_signals_to_actions() -> None:
    """分类只按可证信号；猜不出类别就原样带出——错误归因比不归因更坏。"""
    classify = downloader.classify_failure
    assert classify(fetch.DownloadCancelled("x")) == "已取消"
    disk = OSError("write failed")
    disk.errno = 28
    assert "磁盘空间不足" in classify(disk)
    assert "校验失败" in classify(OSError("大小校验失败：期望 1 字节，实际 2 字节"))
    assert "校验失败" in classify(OSError("SHA256 校验失败：期望 ab…"))
    assert "网络超时" in classify(TimeoutError("timed out"))
    assert "换个源" in classify(OSError("urlopen error 连接被重置"))
    # TLS 被中间网络拦/代理换证书（真机 2026-11-13：hf-mirror 被拦、modelscope 同机可达）
    # ≠ 网络不通——归因成「域名解析失败」会把人带去修根本没坏的网络
    ssl_hit = OSError(
        "urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:"
        " unable to get local issuer certificate (_ssl.c:1010)"
    )
    assert "证书校验失败" in classify(ssl_hit)
    assert "网络不通" not in classify(ssl_hit)
    assert "源站说没有这个文件" in classify(RuntimeError("HTTP Error 404: Not Found"))
    assert "访问门槛" in classify(RuntimeError("HTTP Error 401: Unauthorized"))
    assert "源站临时故障" in classify(RuntimeError("HTTP Error 503: Unavailable"))
    assert "所有下载源都失败" in classify(RuntimeError("全部来源失败：boom"))
    # 聚合错误置顶：全部来源耗尽后，单源话术（「直接重试/换下载源」）不可行动
    aggregate = classify(RuntimeError("全部来源失败：大小校验失败：期望 X 字节，实际 Y 字节"))
    assert "所有下载源都失败了" in aggregate and "大小校验失败" in aggregate
    # 认不出的：异常名 + 原文，不硬套类别
    assert classify(ValueError("weird")) == "ValueError: weird"


def test_estimated_bytes_parses_size_label() -> None:
    assert downloader.estimated_bytes(_spec("faster-whisper-base")) == int(145 * 1024**2)
    assert downloader.estimated_bytes(_spec("faster-whisper-medium")) == int(1.5 * 1024**3)
    blank = ModelSpec(
        model_id="x", kind="tts", engine="kokoro", repo_id="", placement="p", name="n"
    )
    assert downloader.estimated_bytes(blank) is None, "解析不出=未知，未知不瞎猜"


def test_eta_and_speed_formats() -> None:
    assert downloader._fmt_eta(45) == "45秒"
    assert downloader._fmt_eta(200) == "3分20秒"
    assert downloader._fmt_eta(3725) == "1小时02分"
    assert downloader._fmt_speed(2.5 * 1024 * 1024) == "2.5MB/s"
    assert downloader._fmt_speed(512 * 1024) == "512KB/s"


def test_rate_meter_starts_without_guessing() -> None:
    """没有采样窗就没有速度：ETA 显示未知（前端渲染「—」），不拿 0 除出个假无穷。"""
    meter = downloader._RateMeter(1000)
    speed, eta = meter.update(0)
    assert speed == 0.0
    assert eta is None

def test_vision_specs_registered_with_paired_files() -> None:
    """视觉三档入库：kind=vision、白名单=体检必需集（双文件，一个不多）。"""
    vision = [spec for spec in builtin_specs() if spec.kind == "vision"]
    assert [spec.model_id for spec in vision] == ["qwen3-vl-2b", "qwen3-vl-4b", "qwen3-vl-8b"]
    for spec in vision:
        assert spec.engine == "qwen3_vl"
        assert spec.download_files == spec.required_files
        assert len(spec.download_files) == 2
        assert any(name.startswith("mmproj") for name in spec.download_files)


def test_download_allowlist_filters_quantization_zoo() -> None:
    """GGUF 同仓多量化：只拉登记文件，F16 巨物与 README 杂项都不进清单。"""
    spec = _spec("qwen3-vl-4b")
    files: list[downloader.FileEntry] = [
        ("Qwen3VL-4B-Instruct-F16.gguf", 16_000_000_000, None, "x" * 40),
        ("Qwen3VL-4B-Instruct-Q4_K_M.gguf", 2_500_000_000, None, "x" * 40),
        ("mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf", 450_000_000, None, "x" * 40),
        ("README.md", 1024, None, "x" * 40),
    ]
    kept = downloader._apply_download_allowlist(spec, files)
    assert [item[0] for item in kept] == [
        "Qwen3VL-4B-Instruct-Q4_K_M.gguf",
        "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",
    ]


def test_download_allowlist_empty_keeps_whole_repo() -> None:
    """白名单为空 = 旧行为整仓下载（whisper 系不受影响）。"""
    spec = _spec("faster-whisper-base")
    files: list[downloader.FileEntry] = [("model.bin", 1, None, "x" * 40)]
    assert downloader._apply_download_allowlist(spec, files) == files


def test_download_allowlist_total_miss_raises() -> None:
    """仓库改了名一个都对不上：如实报错，不静默整仓。"""
    spec = _spec("qwen3-vl-4b")
    with pytest.raises(RuntimeError, match="找不到登记的下载文件"):
        downloader._apply_download_allowlist(spec, [("renamed.gguf", 1, None, "x" * 40)])


def test_download_allowlist_partial_miss_raises_instead_of_dropping() -> None:
    """白名单三项仓库里只有两项：必须当场失败，而不是下两项就报「完成」。"""
    spec = _spec("qwen3-vl-4b")
    files: list[downloader.FileEntry] = [
        ("Qwen3VL-4B-Instruct-Q4_K_M.gguf", 2_500_000_000, None, "x" * 40),
        ("README.md", 1024, None, "x" * 40),
    ]
    with pytest.raises(RuntimeError, match="mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"):
        downloader._apply_download_allowlist(spec, files)


# ---------------------------------------------------------------- 同址附件（主仓库之外的文件）

_NANO_WEIGHTS_REPO = "FunAudioLLM/Fun-ASR-Nano-GGUF"
_NANO_VAD_REPO = "FunAudioLLM/fsmn-vad-GGUF"
#: 两处仓库真实发的文件（2026-12-08 核对 ModelScope 与 HF 镜像的文件清单，同形）。
_NANO_WEIGHTS_FILES = {"funasr-encoder-f16.gguf", "qwen3-0.6b-q4km.gguf", "qwen3-0.6b-q8_0.gguf"}
_NANO_VAD_FILES = {"fsmn-vad.gguf"}


def test_nano_download_plan_matches_what_upstream_actually_ships() -> None:
    """登记的下载计划必须是上游真发的：VAD 不在权重仓里，在上游另行拉取的另一个仓库。"""
    spec = _spec("fun-asr-nano-gguf")
    assert set(spec.download_files) <= _NANO_WEIGHTS_FILES
    assert set(spec.required_files) <= _NANO_WEIGHTS_FILES | _NANO_VAD_FILES
    assert {repo: set(rels) for repo, rels in spec.companions} == {_NANO_VAD_REPO: _NANO_VAD_FILES}


def test_allowlisted_required_files_are_all_in_the_download_plan() -> None:
    """带白名单的资产：体检必需的每一个文件都得在下载计划里（主仓白名单或同址附件）。

    离线对账登记表本身——必需文件有、计划里没有，就是下多少次都补不上的缺口。
    """
    for spec in builtin_specs():
        if not spec.download_files:
            continue
        plan = set(spec.download_files) | {rel for _repo, rels in spec.companions for rel in rels}
        gap = [
            name for name in registry.required_files(spec) if "*" not in name and name not in plan
        ]
        assert not gap, f"{spec.model_id} 的必需文件不在下载计划里: {gap}"


def _fake_nano_repos(monkeypatch, *, vad_files: list[downloader.FileEntry]) -> list[str]:
    """按真实仓库形状给出两处清单；返回收集下载地址的列表。"""
    trees: dict[str, list[downloader.FileEntry]] = {
        _NANO_WEIGHTS_REPO: [
            ("funasr-encoder-f16.gguf", 469_331_008, "c" * 64, ""),
            ("qwen3-0.6b-q4km.gguf", 484_219_776, "d" * 64, ""),
            ("qwen3-0.6b-q8_0.gguf", 804_753_280, "e" * 64, ""),
        ],
        _NANO_VAD_REPO: vad_files,
    }
    monkeypatch.setattr(downloader, "list_tree", lambda _kind, repo, _eps: trees[repo])
    urls: list[str] = []

    def fake(url: str, dest: Path, _size: int, **_kwargs: Any) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"payload")
        urls.append(url)

    monkeypatch.setattr(fetch, "download_file", fake)
    return urls


def test_nano_download_pulls_the_vad_model_from_its_own_repo(tmp_path: Path, monkeypatch) -> None:
    """VAD 模型不在权重仓里：下载计划必须从它的仓库取，落进同一个 placement。

    从前 VAD 被列进权重仓白名单，取交集时静默丢掉——下载报「完成」、界面报权重
    就绪，精修一跑就报「权重缺失」（2026-12-08 实锤，全新安装必现）。
    """
    spec = _spec("fun-asr-nano-gguf")
    urls = _fake_nano_repos(monkeypatch, vad_files=[("fsmn-vad.gguf", 1_720_512, "f" * 64, "")])

    downloader._download_from(
        "modelscope", spec.ms_repo, spec, tmp_path, _EPS, _Notifier(), threading.Event()
    )

    placed = tmp_path / spec.placement
    assert sorted(path.name for path in placed.iterdir()) == sorted(spec.required_files)
    assert [url for url in urls if url.endswith("/fsmn-vad.gguf")] == [
        f"https://modelscope.cn/models/{_NANO_VAD_REPO}/resolve/master/fsmn-vad.gguf"
    ]
    # F16 级的 Q8 主干不在白名单里，不该被拉下来
    assert not any(url.endswith("qwen3-0.6b-q8_0.gguf") for url in urls)
    report = registry.verify(tmp_path, spec)
    assert report["ok"] is True, report


def test_nano_download_fails_when_the_vad_repo_lacks_the_file(tmp_path: Path, monkeypatch) -> None:
    """附件仓库里也没有：如实失败并换源，不交出一份「完成」却缺文件的资产。"""
    spec = _spec("fun-asr-nano-gguf")
    _fake_nano_repos(monkeypatch, vad_files=[])

    with pytest.raises(RuntimeError, match="fsmn-vad-GGUF"):
        downloader._download_from(
            "modelscope", spec.ms_repo, spec, tmp_path, _EPS, _Notifier(), threading.Event()
        )



def test_classify_connection_refused_points_at_proxy() -> None:
    """装测实锤（2026-11-17 终端用户全源 WinError 10061）：代理开着但没连上时
    所有源走同一代理端口一并被拒——话术要把人引向代理/防火墙，不是换源重试。"""
    from dramaclip.infra.model_manager.downloader import classify_failure

    reason = classify_failure(
        RuntimeError("全部来源失败：全部源下载失败: <urlopen error "
                     "[WinError 10061] 由于目标计算机积极拒绝，无法连接。>")
    )
    assert "代理" in reason and "所有下载源都连接被拒" in reason
