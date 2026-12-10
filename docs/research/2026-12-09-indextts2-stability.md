# IndexTTS2 导出稳定性整改（2026-12-09）

## 1. 故障现象

2026-12-09 15:55 与 16:12 两批导出各出现 3 条级联失败：

- `mono-3`：`WorkerWatchdogTimeout`，900s 合成应答看门狗杀进程。
- `long1-intro`：`IndexTTS worker 就绪握手无应答（进程已退出）`。
- `dual-2`：同款握手无应答。

日志见 `data/logs/backend.log`：15:55:19 与 16:12:18 多条导出在毫秒级同时失败，且都使用 `engine=indextts2`、`tts_slots=1`。

## 2. 根因

1. **多导出共享 slot-0 worker**：每个导出的 `_EnginePool` 都绑定全局 `_BRIDGE`，`WorkerBridge._io_lock` 只保证串行，不保证调用者持有的进程句柄仍有效。
2. **崩溃后等待者继续用旧句柄**：旧实现只在 EOF/看门狗时清空 `_proc`，当前请求直接抛错；等待中的其他导出随后对旧进程写请求或读握手，于是一起失败。
3. **缺少当前请求重建重试**：错误文案写“下次合成自动重建”，但本次失败不会重建，单段崩溃直接拖死整条方案。
4. **低显存切块过大**：真实冒烟中 6 字文本推理 133.45s、RTF 60.8；原 120 字切块会让 90 字 `mono-3` 轻松超过 900s 看门狗。

## 3. 修复

- `local_bridge.WorkerBridge` 新增 `WorkerTransportError`，统一 EOF、broken pipe、失效句柄、不可解析协议行。
- 新增 `discard(proc)`：清除旧进程/就绪行记账，仍存活的坏进程强杀，避免下一轮复用。
- `IndexTts2Engine._synth_one` 对传输故障做一次有界重建重试；保留首个与末次错误，不无限重试。
- IndexTTS2 内部切块上限从 120 字收紧到 32 字；超时/崩溃只重做当前块，不拖死整条方案。
- 显式引擎选择不变：IndexTTS2 失败不会静默回退 Edge/Kokoro。

## 4. 验证

- `tests/engines/tts/test_indextts2_bridge.py`：覆盖崩溃 EOF、broken pipe、看门狗、并发等待者重建。
- `tests/engines/tts/test_long_text_synth.py`：覆盖 600 字切块与真实 90 字失败文本切块。
- TTS/字幕专项：301 项通过；Ruff、Mypy、文档引用与差异检查通过。
- `npm run test:core`：8/8 通过。
- 真实 IndexTTS2 冒烟：`稳定性测试。` 成功产出 2.194s / 22050Hz 单声道 WAV；模型加载与推理成功，未留下孤儿 worker。

## 5. 运行建议

- 低显存机器保持 `hardware.tts_parallel=1`，避免分析、视觉、导出同时抢显存。
- 导出失败后直接重试该方案：已完成旁白走缓存，只补失败/缺失段。
- 若持续出现 900s 超时，先查 `data/logs/backend.log` 的 worker stderr 与显存占用；不要把调大超时当根治。
- Windows 强杀 Electron/服务仍可能绕过优雅回收；当前已确认无残留 worker，后续如需进程树级保障，应给 worker 绑定 Kill-on-Close Job Object。
