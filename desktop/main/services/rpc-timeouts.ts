/** 单次 RPC 的客户端等待预算（毫秒，主进程侧）。
 *
 * 背景（2026-12-04 立案）：默认预算只有 30s，而渲染层经 `ipc.ts` 转发时**从不带
 * 超时**——所有前端调用都吃这一个 30s 硬上限。重活（扫几十集的 ffprobe、
 * `analysis.results` 大返回、LLM 规划、ASR/TTS 自检、模型体检）在满负载机器上
 * 十几秒到几分钟不等，一律 30s 就死，用户看到的是「到处 RPC 远程错误」外加
 * Electron 包的一层 `Error invoking remote method 'rpc'`。
 *
 * 纪律：**预算按方法给，不给全局放大**。默认仍是 30s——真挂死的调用要尽快浮出来；
 * 只有确知可能是长活的方法单列。表里每个键都必须是协议里的 RPC（单测以
 * METHOD_NAMES 全覆盖钉死，防拼错方法名留下永不生效的死项）。
 */

export const DEFAULT_RPC_TIMEOUT_MS = 30_000;

/** 分钟级（LLM / 模型 / 逐集扫描）：留足余量，别让用户在出片时反复失败重试。 */
const LONG = 180_000;

const METHOD_TIMEOUT_MS: Readonly<Record<string, number>> = {
  // 扫集：逐集 ffprobe（实测 10 集空闲 4.6s，满负载出片时数倍）+ 限预算封面
  'project.scan_episodes': LONG,
  'project.get': 60_000,
  // 首屏聚合读四本账（逐集读分析行）：10 集以内毫秒级，几十集要给余量
  'project.overview': 60_000,
  // 梗概要真调一次 LLM（同叙事链路的往返预算）
  'project.overview_narrative': LONG,
  'project.duplicate': 60_000,
  // 补封面：服务端自带 8s 预算，但整库轮次与排队仍可能超 30s
  'project.ensure_covers': 60_000,
  'export.ensure_covers': 120_000,
  // 分析结果体量大（全剧台词/画面轨），16MB 上限内也可能几十秒
  'analysis.results': 90_000,
  'analysis.episodes': 60_000,
  'analysis.episode_detail': 60_000,
  'analysis.export_transcripts': LONG,
  // 角色名归一：三条都要扫全剧 asr_segments（句数级遍历），不是单条查询
  'analysis.speaker_alias_table': 60_000,
  'analysis.speaker_rename_preview': 60_000,
  'analysis.speaker_rename_apply': 60_000,
  // 跨集角色命名：规则扫描遍历全剧 ASR；AI 消解是多集云端 LLM 往返（分钟级）；
  // 采纳要写「集|标签」映射并重建故事档案。只读列表/忽略单行仍吃默认 30s。
  'analysis.character_resolve': 120_000,
  'analysis.character_resolve_ai': 300_000,
  'analysis.character_adopt': 120_000,
  // 音色库：建卡要复制 seed 并跑一遍参考音质检（解码 + 分帧），不是纯写一行
  'voice.list': 30_000,
  'voice.create': 120_000,
  // 导入除了解码质检，还要跑一遍 ASR 数说话人数（Paraformer + CAM++ 首次要加载模型）
  'voice.import': 300_000,
  'voice.update': 30_000,
  'voice.archive': 30_000,
  // 提取要跑一遍 MDX 人声分离（长剧 3~8 分钟），超时给足；失败由服务端原话带回。
  'voice.extract_from_project': 900_000,
  'voice.project_state': 30_000,
  'project.set_voice': 30_000,
  'analysis.start': 60_000,
  // 规划/推荐/标题/发布包：一次要跑多条 LLM 往返
  'narration.plan_variants': 300_000,
  'narration.recommend_modes': LONG,
  'narration.generate_titles': LONG,
  'narration.update_titles': 60_000,
  'narration.publish_pack': 120_000,
  // 出片：提交要建任务并对封面板，重裁图逐平台拉起 ffmpeg
  'export.submit': 120_000,
  // 一键选片在提交前还要做音色预检（可能探测本地引擎），预算与手动提交对齐。
  'export.quick_cut': 120_000,
  // 自动批量要串行完成多条音色预检与提交，预算在单条选片之上放宽。
  'export.auto_batch': 180_000,
  'export.retry': 60_000,
  'export.platform_covers': LONG,
  'export.selfcheck': 60_000,
  'export.publish_report': 120_000,
  'export.import_settlement_csv': 120_000,
  // 引擎：自检真要加载模型。ASR 在 CPU 上十几秒；TTS 大模型在缺少 GPU 内核的老卡
  // （如 Maxwell sm_52）上会先撞 CUDA 错误再熔断重建到 CPU，4GB 级权重冷载加合成
  // 实测约百秒，共享 TTS worker 时还要排队。与服务端单次合成 600s 上限对齐，
  // 避免客户端先超时放弃、后端却在几十秒后写回成功账本（界面仍挂“待自检”）。
  'engines.selftest': 600_000,
  'engines.selftest_results': 60_000,
  'engine_configs.test': 120_000,
  'engine_configs.models': 60_000,
  // TTS：试听/清理参考音/自动选音色都可能先加载模型
  'tts.preview': LONG,
  'tts.clean_reference': 600_000,
  'tts.auto_voice': 600_000,
  // 工具箱：改写在云端 LLM，TTS 在本地模型
  'tools.tts': 300_000,
  'tools.rewrite': LONG,
  'tools.extract_start': 60_000,
  'tools.asr_start': 60_000,
  'tools.get_result': 60_000,
  // 模型库：体检要读盘算体积，导入前检查要读大文件头
  'models.list': 60_000,
  'models.verify': LONG,
  'models.import_inspect': 120_000,
  'models.import_commit': LONG,
  'models.orphan_list': 120_000,
  'models.clean_orphan': 120_000,
  'models.clean_residue': 120_000,
  'models.download': 60_000,
  'models.runtime_import_local': 300_000,
  'models.llama_install': 60_000,
  'bgm.rescan': LONG,
  'bgm.generate': 60_000,
  // 设置：写 settings 会连带动 agent 网关热更新
  'settings.update': 60_000,
  'system.health': 60_000,
};

/** 该方法该等多久：未登记即默认 30s。 */
export function timeoutFor(method: string): number {
  return METHOD_TIMEOUT_MS[method] ?? DEFAULT_RPC_TIMEOUT_MS;
}

/** 已登记的方法名（单测用；运行时不读）。 */
export function timeoutEntries(): readonly (readonly [string, number])[] {
  return Object.entries(METHOD_TIMEOUT_MS);
}
