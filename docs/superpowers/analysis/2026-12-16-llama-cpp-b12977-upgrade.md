# llama.cpp 升版记录：b12376 → b12977（2026-12-16）

状态：**已完成**。对应 0.3.0 主线里与 audio.cpp 并列的「llama.cpp 升版」子项；只影响视觉描述（`llama-server` + `mmproj`），不动 ASR 的 `llama-funasr-cli.exe`。显卡支持矩阵与后续核对清单见 `docs/09-视觉运行时显卡支持矩阵.md`。

## 1. 钉版与资产

钉到 **b12977**（llama.cpp 稳定发布 **v1.1.1** 对应的构建，2026-12-04 发布），不追 12-16 的日更 b13361。

Windows x64 共登记 **4 个变体 / 6 份归档**，覆盖 N 卡新旧架构、AMD / Intel 显卡与无独显机型：

| 变体 | 归档 | 字节数 | SHA256（GitHub Release digest） |
| --- | --- | --- | --- |
| `cuda135` | `llama-b12977-bin-win-cuda-13.5-x64.zip` | 234,761,095 | `9498ee96fc0f1864422d0d9cc82edb0d5e604e3dc1b4dc80560d356a5d623a6e` |
| `cuda135` | `cudart-llama-bin-win-cuda-13.5-x64.zip` | 426,314,199 | `c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba` |
| `cuda124` | `llama-b12977-bin-win-cuda-12.4-x64.zip` | 375,547,503 | `0a95aeee1a1289fb88b982f40885d9a404a5d924d127c8f8b75e6242a24a9591` |
| `cuda124` | `cudart-llama-bin-win-cuda-12.4-x64.zip` | 391,443,627 | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` |
| `vulkan` | `llama-b12977-bin-win-vulkan-x64.zip` | 38,599,391 | `7eb25d19b6279242eadcd6bca45a1ffb2660b7de7fe074014ae6e2dc739c511f` |
| `cpu` | `llama-b12977-bin-win-cpu-x64.zip` | 25,598,865 | `1c61e1b217253870cd32b1f8b066c8d9873776b30a3f26720f33468361dd78f8` |

资产来自 `https://github.com/ggml-org/llama.cpp/releases/download/b12977/...`，按 GitHub Release digest 校验。`cuda124`、`vulkan`、`cpu` 实下载核对过字节数与哈希（vulkan 另做真机冒烟，见 §2）；`cuda135` 的字节数与 digest 取自同一 Release API，未跑通——本机 Maxwell 不在 13.x 内核覆盖内。

### 选型阶梯（`llama_assets.variant_for`）

1. **算力 ≥ 10.0（Blackwell：数据中心 sm_100 / 消费级 sm_120）**：驱动 CUDA ≥ 13 → `cuda135`；否则 `vulkan`（12.4 构建没有 sm_100/120 内核，13.x 是唯一带 Blackwell 内核的档）。
2. **算力 ≥ 7.5（Turing / Ampere / Ada）**：驱动 CUDA ≥ 13 → `cuda135`；≥ 12 → `cuda124`；都不够 → `vulkan`。
3. **算力 5.0–7.4（Maxwell / Pascal / Volta）**：`cuda124`（13.x 已删除这些架构的内核）；驱动 < 12 → `vulkan`。
4. **算力 < 5.0（Kepler 及更老）**：`vulkan`。
5. **算力读不出（驱动异常 / 非标准设备）**：CUDA ≥ 12 → `cuda124`，否则 `vulkan`。
6. **非 N 卡但有显卡（AMD / Intel / other）**：`vulkan`。
7. **无可用显卡**：`cpu`。

### 刻意不引的后端

- `ROCm`：Windows 官方包只覆盖少数旗舰卡且要求 HIP SDK，315MB 换来的覆盖太窄。
- `SYCL`：要 Intel oneAPI 运行时，上游这条线已式微。
- `OpenVINO`：Intel CPU / NPU 与 CPU 档重叠，收益不抵一份 108MB 资产。
- `arm64` 全套：DramaClip 是 x64 Electron，x64 进程装不了 arm64 DLL。

## 2. 真机回归

环境：Windows / Quadro M4000 8GB（Maxwell，算力 5.2）/ 模型 `qwen3-vl-2b`（`Qwen3VL-2B-Instruct-Q4_K_M.gguf` + `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf`，未重下模型）。按新阶梯本机落 `cuda124`，与实测一致。

| 检查 | CPU 构建 | CUDA 12.4 构建 |
| --- | --- | --- |
| `llama-server.exe --version` | `version: 1.1.1-dev (build 12977, commit 1579b0254)`，`Clang 22.1.8 Windows x86_64` | 同左 |
| `--list-devices` | `Available devices: (none)` | `CUDA0: Quadro M4000 (8191 MiB, 7305 MiB free)` |
| 启动参数 | `--mmproj` / `--ctx-size` / `--threads` / `--device` / `--n-gpu-layers` / `--port` 全在 | 同左 |
| `VisionSession` 健康与回执 | `/health` 拉起 4.8s，`requested=cpu resolved=cpu actual=cpu` | `/health` 拉起 28.0s，`requested=cuda resolved=cuda actual=cuda device=Quadro M4000`（当时 `cuda` 还未归一为 `gpu` 承诺） |
| 单图 chat 请求 | 8.8s，157 字符，返回可解析 JSON（index/shot/scene/people/action/mood/watch_score/hook_strategy） | 10.3s，157 字符，结构相同 |
| 关闭进程 | 14.0s 内退出并置空 `_proc` | 38.7s 内退出并置空 `_proc` |

`cuda135` 在 Maxwell 上无法验证（13.x 无该架构内核）。`vulkan` 做了真机冒烟（2026-12-16 下载 38,599,391 字节、SHA256 一致后解压到临时目录）：

| 检查 | Vulkan 构建 |
| --- | --- |
| `--list-devices` | `Vulkan0: Radeon RX 5500 XT (8176 MiB, 7382 MiB free)`、`Vulkan1: Quadro M4000 (8346 MiB, 7578 MiB free)` |
| 指定 `--device Vulkan1` 拉起 2B 档 | `using device Vulkan1 (Quadro M4000) (0000:01:00.0)`，`offloaded 29/29 layers to GPU`，`mtmd_backends: using Vulkan1 backend` |
| `/health` | 9.2s 返回 200（模型加载 6.0s），进程正常拉起与关闭 |

解析与选卡用这段真实输出回灌验证：`parse_devices` 认出两张卡，`choose(build="vulkan")` 选空闲显存更高的 M4000；需要 7.5GB 时 auto 判「余量不足」不上、显式 `gpu` 不做余量把关。Vulkan 推理请求本轮未复跑，性能依据是早前同机实测：4B 档四图一组 CPU ≈215s、Vulkan ≈100s、CUDA ≈54s；同机 RX 5500 XT 走 Vulkan ≈200s（≈CPU）。所以 Vulkan 的定位是「能跑、覆盖广」，不是「比 CPU 快」。

## 3. 代码改动

- `service/dramaclip/infra/model_manager/llama_assets.py`
  - `LLAMA_TAG` → `b12977`；`_VARIANTS` 四变体（`cuda135` / `cuda124` / `vulkan` / `cpu`）+ `variants()` / `assets_for()`。
  - `variant_for()` 按上表阶梯选档，`variant_reason()` 给人话理由。
  - 安装改为**先下完变体内全部归档再统一解压**，避免只剩 exe、DLL 未落位时被 `installed()` 误判就绪；中途失败清理已下归档。进度 0–80 下载、80–99 解压、100 完成。
  - **不提供旧版就地升级 / 备份 / 回滚**：已安装即视为就绪，换版本由用户卸载重装（安装器勾选删除运行环境），或手动删除 tools/llama.cpp 后重下。
- `service/dramaclip/infra/llama_device.py`
  - `CudaDevice` → `GpuDevice`；`list_cuda_devices` → `list_devices`；`parse_devices` 放宽为 `名称: 型号 (总 MiB, 空闲 MiB free)`，支持 CUDA / Vulkan / SYCL / ROCm / Metal 行。
  - 新增 `backend_of()`（含 `MTL` → metal）、`BACKEND_DLLS`、`build_backend()`（按 `ggml-cuda/vulkan/sycl/rocm.dll` 判构建类型）、`has_gpu_build()`。
  - `choose()` 增加 `build` 参数：CUDA 优先于 Vulkan，同后端按空闲显存降序；空清单按构建类型给不同原因。
- `service/dramaclip/engines/vision/runtime.py`
  - `_device_intent()` 统一归一 `auto` / `gpu` / `cpu`：`cuda` 为遗留别名归 `gpu`，`xpu` / `dml` 视作 `auto`。
  - 回执的 `resolved` / `actual` 写真实后端（`cuda` 或 `vulkan`）；显式 `gpu` 失败直接 `ComputeUnavailableError`，不静默降速。
- `service/dramaclip/infra/compute.py`：`_GPU_LINES` 扩为 `cuda/vulkan/sycl/rocm/metal/xpu/dml`，CPU 回退校验复用该集合。
- `service/dramaclip/api/system.py`：health 传 `visual_backend`（后端名）替代原 `visual_cuda_build` 布尔。
- `service/dramaclip/infra/device_profile.py`：视觉能力表按「N 卡 CUDA 档 / Vulkan 档 / 未装 / 无卡」四路给 `ok` / `ready` / 原因；AMD / Intel 有卡即硬件可行，装 Vulkan 档即就绪。
- `desktop/src/features/engines/LlamaRuntimeSlot.tsx`、`RuntimeTab.tsx`、`VisionTab.tsx`：变体标签（CUDA 13.5 / CUDA 12.4 / Vulkan / CPU）与体积文案；「GPU」写清是承诺、后端由构建决定。
- `protocol/schemas/models.json`：`models.llama_status` / `models.llama_install` 的 summary 补四变体口径。
- 整理文件内历史性 / 冗长注释，保留必要约束说明；`commentHygiene.ratchet.json` 对应两条键已清。

## 4. 本机状态

- 开发态 `D:\PersonProjects\DramaClip\data\tools\llama.cpp` 已替换为 b12977 / cuda124；旧版备份目录已移除。
- `%APPDATA%\dramaclip\data\tools\llama.cpp` 安装版副本未改；如需更新，按产品约定卸载重装并在卸载时选择删除模型与运行环境，或删除该 `llama.cpp` 目录后重新下载。

## 5. 测试

- 后端：`ruff check` 全绿；`mypy`（6 个改动模块）无问题；定向四组（`test_llama_assets` / `test_llama_device` / `test_runtime` / `test_device_profile_multi_vendor`）通过；设备解析、视觉引擎与 system 健康共 116 passed；**全量 `pytest -q` 退出码 0**（含行帽、注释台账、文档引用三道门禁）。
- 前端：`npm run typecheck` 通过；`npm run lint` 0 error（10 条历史 `react-refresh` warning）；**全量 vitest 159 文件 / 1187 passed**。
- 未跑：CUDA 13.5 真机冒烟（本机 Maxwell 不支持）；Vulkan 未做推理请求压测。
