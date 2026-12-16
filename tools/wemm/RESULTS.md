# WeMM-Video-2B 本机实测记录

日期：2026-12-14　机器：i7-10700F / 64GB / 无可用 GPU（Quadro M4000 8GB，Maxwell）
样本：`data/outputs/44cdae516e5e4c049323f550d8845547/全职妈妈的逆风翻盘_raw_clip_0ef85c.mp4`
（28.0s，h264+aac，竖屏 1104×1920，画面自带硬字幕，音轨是人声 + 原片伴奏）

## 一、跑通需要的三处补丁

官方示例假定 Linux + CUDA + transformers 5.2.0，本机全不满足。三个坑依次是：

1. **torchcodec 找不到 FFmpeg 共享库**（`libtorchcodec_core*.dll` 全部 FileNotFoundError）。
   本机 ffmpeg 8.1.1 是 essentials 静态版，只有 exe 没有 DLL。
   → `tools/wemm/ffmpeg_media.py`：用 ffmpeg 命令行直接抽帧（`select` 精确帧号 + rawvideo）
   和抽音轨（f32le / 16k / 单声道），patch 掉 `wemm_media.decode_video` / `decode_audio`。
2. **transformers 5.19 已经删了模型依赖的老 API**（`invert_attention_mask`、`Qwen3_5DynamicCache.get_query_offset`）。
   在项目 `service/.venv`（transformers 5.19.0）里打补丁是死路，越补越多。
   → 独立环境 `tools/wemm/.venv`：`transformers==5.2.0` + `torch 2.15.0` + `torchvision`，与后端 venv 隔离。
3. **qformer / audio_proj 在仓库代码里硬编码 bfloat16 构建**，float32 加载后 CPU 上报
   `mixed dtype (CPU): expect parameter to have scalar type of Float`；而纯 bf16 又会在 BERT 里
   报 `float != BFloat16`（CPU 的 softmax 把 bf16 抬成 float32）。
   → 加载完统一 `model.to(torch.float32)`。

跑起来的命令：

```
.\tools\wemm\.venv\Scripts\python.exe tools\wemm\run_wemm.py ^
  --video service\scratch\wm_nosub.mp4 ^
  --prompt-file tools\wemm\prompt_transcribe.txt ^
  --dtype float32 --fps 1.0 --max-frames 16 --total-pixels 1200000 --max-new-tokens 300
```

## 二、速度（CPU float32）

| 配置 | 输入 token | 生成 | 耗时 |
| --- | --- | --- | --- |
| 8 帧 / 60 万总像素 / 24 token | 938 | 24 | 33 s |
| 16 帧 / 120 万总像素 / 300 token | 1513 | 300 | 146 s |

即 28 秒素材，跑一遍「看懂 + 转写」约 2.5 分钟，大约是实时的 5 倍。
16 帧只能覆盖到 24 秒，尾部 4 秒被 max_new_tokens 截掉了。

## 三、三方对照（同一段音频）

| 时间 | faster-whisper medium（现有方案） | WeMM 带字幕原片 | WeMM 去字幕版 |
| --- | --- | --- | --- |
| 0-3s | 你不等鸡蛋了 / 不等了你自己吃吧 | 男子说「不等了，你自己吃吧」（漏第一句） | 女子问「你不等鸡蛋了？」✓ |
| 3-5s | 一个鸡蛋馍鸡二十分钟 / 陈旭 | 「一个鸡蛋磨叽20分钟」/「陈旭！」 | 同左 ✓ |
| 8-11s | 妈妈 / 妈妈 | 女子说「妈妈妈妈妈妈」✗（其实是婴儿） | 婴儿发出「妈妈」的叫声 ✓ |
| 11-13s | 干嘛呢 / 你回来了 | 「你你你回来了嘛呢」✗（混了） | 「你回来了」✓ |
| 16-21s | 我连站都站不起来 / 你让我煮粥 / 那你点个外卖呗 / 我又不是你保姆 | 与 whisper 一致 ✓，并标注「女子躺在地上，男子坐在沙发上看手机」 | 同左 ✓，多了「表情痛苦」 |
| 24-28s | 你要是觉得 / 他就该在家带孩子 / 就该没收入就该伺候你 | 截断，未输出 | 截断，未输出 |

## 四、结论

**能用，但不是用来替 ASR 的。**

- **音画确实在一起判断**：它能给出「女子躺在地上，对男子说：我连站都站不起来」这种
  说话人 + 姿态 + 台词的绑定，faster-whisper 给不了；把「妈妈」判成婴儿叫声而不是女人说话，
  也是靠画面纠正的。
- **BGM 没有变成歌词**：28 秒里伴奏一直在，两份输出都没有出现任何歌词幻听，
  也没有把音乐段落写成台词。但它同样**没有**按提示词输出「（音乐/音效，无台词）」标记，
  说明「主动区分音乐段」这个能力弱于宣传，只是「不瞎编」。
- **2B 会出错**：带字幕版第一句就漏了、把「干嘛呢」写成「你你你回来了嘛呢」。
  去字幕版反而更准——说明它主要靠听，字幕没帮上忙（16 帧、每帧约 15 万像素，字幕根本读不清）。
- **速度不适合实时**：28 秒片子 2.5 分钟，等于用户等一条切片要多花 5 倍时长。
  要真正用起来得上 GPU，或换更小的量化版。
- **它给的是「镜头理解」**：谁在做什么、和谁说话、情绪如何。
  这正好是 DramaClip 现在靠 ASR 全文 + 画面抽帧拼不出来的那一层。

## 五、对项目的建议（待拍板）

1. 短期不接入主流程。2B 在 CPU 上 2.5 分钟/条，接进去只会让切片更慢。
2. 值得做的是**独立的小工具**：给一条切片生成「镜头-台词-说话人」对齐表，
   人工复核后再用，不参与自动出片。
3. 真要落地，先解决算力：9B / 35B-A3B 在这台机器上不可能跑，需要有 GPU 的机器或云端。
4. 字幕、纯转写仍然用 faster-whisper，不要换。