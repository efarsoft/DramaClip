# 运行时资产 ModelScope 转存方案（暂不实施）

> 状态：**方案已保存，暂不实施**（2026-12-25）
>
> 范围：`audio.cpp`、`llama.cpp` 运行时安装归档的 ModelScope 下载源。
> 已完成的 Whisper 权重转存（`efarsoft/whisper-large-v3-turbo-audiocpp-gguf`）不在此方案范围内，已单独落地。

## 1. 目标

把当前锁定的 `audio.cpp` / `llama.cpp` GitHub Release 归档原样转存到 ModelScope，作为 Runtime 安装器的一个额外下载源：

**ModelScope → gh-proxy → GitHub 直连**

- ModelScope 可达时优先走 ModelScope，提升国内网络首次安装/换变体的成功率与速度。
- ModelScope 不可达、仓库被删或文件缺失时，自动回退到现有 `gh-proxy` 与 GitHub 直连，不改变原有失败兜底。
- 不修改安装管线的校验与解压逻辑：归档文件名、字节数、SHA256 仍按 `audio_assets.py` / `llama_assets.py` 中已登记的值锁定。

## 2. 资产清单（当前代码版本）

当前安装逻辑使用 `runtime_install.install_archives(...)`，逐个下载归档，校验大小与 SHA256 后解压。

### 2.1 audio.cpp

- 版本 tag：`v0.9.8-mr3-acemusic`
- 代码位置：`service/dramaclip/infra/model_manager/audio_assets.py`
- 来源：`https://github.com/0xShug0/audio.cpp/releases/download`
- 本地当前变体：`vulkan`

| 变体 | 归档文件 | 字节数 | 小计 |
|---|---|---:|---:|
| cuda133 | `audio-v0.9.8-mr3-acemusic-bin-windows-x64-cuda13.3.zip` | 287,408,835 | 862,866,289 B（约 823 MiB） |
| cuda133 | `audio-v0.9.8-mr3-acemusic-cudart-windows-x64-cuda13.3.zip` | 575,457,454 | 同上 |
| cuda124 | `audio-v0.9.8-mr3-acemusic-bin-windows-x64-cuda12.4.zip` | 476,449,968 | 1,083,723,643 B（约 1034 MiB） |
| cuda124 | `audio-v0.9.8-mr3-acemusic-cudart-windows-x64-cuda12.4.zip` | 607,273,675 | 同上 |
| vulkan | `audio-v0.9.8-mr3-acemusic-bin-windows-x64-vulkan.zip` | 91,243,277 | 91,243,277 B（约 87 MiB） |
| cpu | `audio-v0.9.8-mr3-acemusic-bin-windows-x64-cpu.zip` | 39,354,116 | 39,354,116 B（约 37.5 MiB） |

audio.cpp 合计 6 个 zip，约 **1.93 GiB**。

### 2.2 llama.cpp

- 版本 tag：`b12977`
- 代码位置：`service/dramaclip/infra/model_manager/llama_assets.py`
- 来源：`https://github.com/ggml-org/llama.cpp/releases/download`
- 本地当前变体：`cuda124`

| 变体 | 归档文件 | 字节数 | 小计 |
|---|---|---:|---:|
| cuda135 | `llama-b12977-bin-win-cuda-13.5-x64.zip` | 234,761,095 | 661,075,294 B（约 630.5 MiB） |
| cuda135 | `cudart-llama-bin-win-cuda-13.5-x64.zip` | 426,314,199 | 同上 |
| cuda124 | `llama-b12977-bin-win-cuda-12.4-x64.zip` | 375,547,503 | 766,991,130 B（约 731.5 MiB） |
| cuda124 | `cudart-llama-bin-win-cuda-12.4-x64.zip` | 391,443,627 | 同上 |
| vulkan | `llama-b12977-bin-win-vulkan-x64.zip` | 38,599,391 | 38,599,391 B（约 36.8 MiB） |
| cpu | `llama-b12977-bin-win-cpu-x64.zip` | 25,598,865 | 25,598,865 B（约 24.4 MiB） |

llama.cpp 合计 6 个 zip，约 **1.39 GiB**。

### 2.3 体积选项

| 方案 | 内容 | 体积 |
|---|---|---:|
| 全量 | 12 个 zip，覆盖所有变体 | 约 3.4 GiB |
| 本机精简 | audio.cpp `vulkan` + llama.cpp `cuda124` 两个包 | 约 0.8 GiB（818.5 MiB） |

若只转本机包，其他显卡用户仍会回退到 `gh-proxy` / GitHub；建议实施时优先全量，磁盘或上传成本有顾虑再选精简。

## 3. ModelScope 仓库设计

- 仓库：`efarsoft/dramaclip-runtime-mirrors`（公开；可后续迁移到组织账号）
- 类型：ModelScope model 仓库（非官方镜像，README 明确标注）
- 目录结构按版本分目录，禁止覆盖旧 tag：

```text
audio.cpp/v0.9.8-mr3-acemusic/
  audio-v0.9.8-mr3-acemusic-bin-windows-x64-cuda13.3.zip
  audio-v0.9.8-mr3-acemusic-cudart-windows-x64-cuda13.3.zip
  audio-v0.9.8-mr3-acemusic-bin-windows-x64-cuda12.4.zip
  audio-v0.9.8-mr3-acemusic-cudart-windows-x64-cuda12.4.zip
  audio-v0.9.8-mr3-acemusic-bin-windows-x64-vulkan.zip
  audio-v0.9.8-mr3-acemusic-bin-windows-x64-cpu.zip
llama.cpp/b12977/
  llama-b12977-bin-win-cuda-13.5-x64.zip
  cudart-llama-bin-win-cuda-13.5-x64.zip
  llama-b12977-bin-win-cuda-12.4-x64.zip
  cudart-llama-bin-win-cuda-12.4-x64.zip
  llama-b12977-bin-win-vulkan-x64.zip
  llama-b12977-bin-win-cpu-x64.zip
README.md
LICENSE.audio.cpp
LICENSE.llama.cpp
```

- 只上传官方 Release 的原始 zip，**不修改压缩包内容**，保持与代码内 SIZE/SHA256 一致。
- 同时附 README（来源 Release URL、版本、文件大小、SHA256、非官方声明）与上游 LICENSE。
- ModelScope 下载地址模板：

```text
https://modelscope.cn/models/efarsoft/dramaclip-runtime-mirrors/resolve/master/<仓库相对路径>
```

## 4. 代码改动（实施时）

### 4.1 `audio_assets.py`

- 新增 `_MODELSCOPE_ROOT = "https://modelscope.cn/models/efarsoft/dramaclip-runtime-mirrors/resolve/master/audio.cpp"`（或按模块内风格命名）。
- `_sources_for(name)` 返回顺序改为：

```python
[
    f"{_MODELSCOPE_ROOT}/{AUDIOCPP_TAG}/{quote(name)}",
    f"{_PROXY_PREFIX}{base}",
    base,
]
```

- 现有 `install()`、`_extract_zip_tree()`、`required_files`、marker 逻辑保持不变。

### 4.2 `llama_assets.py`

- 新增对应常量与路径前缀 `.../llama.cpp`。
- `_sources_for(name)` 同样改为 `ModelScope → gh-proxy → GitHub`。
- `install()`、`_extract_zip_flat()`、`required_files`、marker 逻辑保持不变。

### 4.3 测试

- `service/tests/infra/model_manager/test_audio_assets.py`
- `service/tests/infra/model_manager/test_llama_assets.py`
- `service/tests/infra/model_manager/test_runtime_manifest.py`

需覆盖：

- 每个归档的 `_sources_for(name)` 顺序：ModelScope 第一、gh-proxy 第二、GitHub 第三。
- ModelScope URL 的版本目录与文件名正确。
- ModelScope 下载失败时仍会尝试后续源；原有大小/SHA256 校验和解压安装测试不回归。

### 4.4 文档

- `docs/09-视觉运行时显卡支持矩阵.md`、`docs/10-语音运行时显卡支持矩阵.md`：补充“运行时归档下载源”说明（可选）。
- `docs/08-算力与驱动统一方案.md`：在运行时下载源说明处补充 ModelScope 镜像与回退顺序（可选）。

## 5. 实施步骤（暂不执行）

1. 确认实施范围：全量 12 个包或本机精简 3 个包。
2. 创建 ModelScope 仓库 `efarsoft/dramaclip-runtime-mirrors`，上传 README 与两套 LICENSE。
3. 下载官方 Release 归档，逐个核对 `audio_assets.py` / `llama_assets.py` 内的字节数与 SHA256。
4. 上传归档到 `audio.cpp/<tag>/` 与 `llama.cpp/<tag>/`，上传后从 ModelScope 文件 API 核对远端 `Size`、`Sha256`。
5. 修改 `_sources_for()` 与测试。
6. 运行相关测试；再实际调用 `fetch.download_file` 从 ModelScope 源下载一个归档（可走临时目录）验证 Range 续传、大小与 SHA256 校验通过。
7. 在界面/日志里确认 `auto` 选源优先 ModelScope，禁用或删除该仓库时能回退到 `gh-proxy` / GitHub。

## 6. 风险与约束

- ModelScope 模型仓库存放 zip/二进制文件不是官方 Weight 分发规范，属于“自建加速镜像”；仓库可能被清理或改名，因此**不能删除原有 GitHub / gh-proxy 兜底源**。
- 不把解压后的 `data/tools/audio.cpp`、`data/tools/llama.cpp` 整目录上传：里面混有运行时生成的 marker、当前机器安装状态和重复 DLL，体积大且不适合分发。
- 保留各运行时上游许可证与来源说明；本方案只做原样转存，不做修改、重打包或再分发以外的声明。
- 仓库账号属于个人账号 `efarsoft`；若后续项目需要长期维护，可把仓库迁移到组织/公共账号，并同步修改 `_sources_for()` 的仓库路径。

## 7. 决策记录

- 2026-12-25：用户要求先保存方案，暂不实施。本文件作为后续实施依据；当前 `audio_assets.py`、`llama_assets.py` 尚未改动，也未上传任何运行时归档到 ModelScope。