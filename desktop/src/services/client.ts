/** 渲染层唯一 IPC 出口（docs/desktop/01 §4）。组件禁止直接调 window.dramaclip。 */
import { RUNTIME_COMPONENT_AUDIO, RUNTIME_COMPONENT_LLAMA } from '@dramaclip/protocol';
import type {
  AbReport, AnalysisJobStatus, AnalysisResults, BgmGenerateRequest, BgmImportRequest, BgmImportResult, BgmLibrary, BgmRescanResult,
  BgmRuntimeStatus, CopyFilesResult, DashboardSummary, DataPaths, DramaClipBridge,
  EngineConfig, EpisodeDetailResult, ExportJob, ExportSubmitResult, ExportTranscriptsResult, HealthResult, ImportInspection,
  ImportRecord, JobInfo, JobsListResult, LlmTraceListResult, ModeRecommendation, ModelInfo, NarrationMode,
  NarrationDraftResult, NarrationPlan, OrphanCopy, PingResult, PlanDetail, PlanTraceResult, PlanVariantsResult, PendingReviewResult, PlatformPack, Project,
  ProjectGetResult, PromptsListResult, PromoTask, RevealResult, SafeZoneMask, ScannedEpisode, SelftestResult,
  ModesMetaListResult, ModesMetaUpdateParams,
  ModesTemplateArchiveParams, ModesTemplateCreateParams, ModesTemplateCreatedResult,
  ModesTemplateDuplicateParams, ModesTemplateExportResult, ModesTemplateFromPlanParams,
  ModesTemplateUpdateParams, ModesTemplateValidateParams, ModesTemplateValidateResult,
  RecheckResult,
  SelftestResults, ServiceEvent, StyleInfo, SubtitlePresetInfo, TitleCandidate, TtsAutoVoiceResult,
  ToolsCleanupResult, ToolsExtractStartResult, ToolsGetResultResult, ToolsRewriteResult,
  ToolsTtsResult, ToolsUsageResult,
  TtsCleanReferenceResult, TtsPreviewResult, VerifyReport, WorkItem as WorksItem,
  PublishData, PublishReport, QuickCutResult, AutoBatchResult, SetCtaResult, StorageInfo, MigrationResult, PerformanceHint,
  OverviewNarrative, OverviewStorylines, ProjectOverview,
  SpeakerAliasTableResult, SpeakerRenameApplied, SpeakerRenamePreview,
  CharacterAdoptResult, CharacterDismissResult, CharacterResolveResult, CharacterSuggestion,
  VoiceBindResult, VoiceImportResult, VoiceProfileView,
  ProjectVoiceState,
  StoryBibleResult, StoryUnderstandingExportResult, StoryUnderstandingResult } from '@dramaclip/protocol';

function bridge(): DramaClipBridge {
  return window.dramaclip;
}

/** 服务端背压码（protocol/schemas/common.json x-error-codes）：请求未被执行，重试安全。 */
const SERVICE_BUSY_MARK = '[-32090]';
/** 只对 busy 退避重试两次；其他错误（参数、业务、超时）立即上抛，不得掩盖真问题。 */
const BUSY_RETRY_DELAYS_MS = [300, 900];

/** 渲染层主动取消（组件卸载、用户放弃等待）：底层调用仍在途，但本 promise 立刻脱手。 */
export class RpcAbortError extends Error {
  constructor(method: string) {
    super(`RPC 已取消: ${method}`);
    this.name = 'RpcAbortError';
  }
}

/** 渲染层截止：主进程按方法预算（rpc-timeouts）之外的显式兜底，仅在调用方传 timeoutMs 时触发。 */
export class RpcTimeoutError extends Error {
  constructor(method: string, timeoutMs: number) {
    super(`RPC 渲染层截止(${String(timeoutMs)}ms): ${method}`);
    this.name = 'RpcTimeoutError';
  }
}

export interface RpcOptions {
  /** 取消信号：abort 后本调用以 RpcAbortError 结束，busy 退避途中的 sleep 也中止。 */
  signal?: AbortSignal;
  /** 渲染层截止毫秒。缺省不吃渲染层超时——按方法预算在主进程侧统一裁决，避免两处口径漂移。 */
  timeoutMs?: number;
}

function raceWithSignals<R>(
  start: () => Promise<R>,
  method: string,
  signal: AbortSignal | undefined,
  timeoutMs: number | undefined,
): Promise<R> {
  if (signal === undefined && timeoutMs === undefined) return start();
  return new Promise<R>((resolve, reject) => {
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const finish = (settle: () => void): void => {
      if (settled) return;
      settled = true;
      if (timer !== undefined) clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
      settle();
    };
    const onAbort = (): void => {
      finish(() => { reject(new RpcAbortError(method)); });
    };
    signal?.addEventListener('abort', onAbort);
    if (timeoutMs !== undefined) {
      timer = setTimeout(() => {
        finish(() => { reject(new RpcTimeoutError(method, timeoutMs)); });
      }, timeoutMs);
    }
    start().then(
      (value) => {
        finish(() => { resolve(value); });
      },
      (error: unknown) => {
        finish(() => {
          reject(error instanceof Error ? error : new Error(String(error)));
        });
      },
    );
  });
}

/** busy 退避睡眠：取消信号在等待途中生效也要立刻脱手，不许睡完再抛。 */
function sleep(ms: number, signal: AbortSignal | undefined, method: string): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted === true) {
      reject(new RpcAbortError(method));
      return;
    }
    const onAbort = (): void => {
      clearTimeout(timer);
      reject(new RpcAbortError(method));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
  });
}

export async function rpc<T>(
  method: string,
  params: Record<string, unknown> = {},
  options: RpcOptions = {},
): Promise<T> {
  const { signal, timeoutMs } = options;
  if (signal?.aborted === true) throw new RpcAbortError(method);
  for (let attempt = 0; ; attempt += 1) {
    try {
      const result = await raceWithSignals(
        () => bridge().rpc(method, params),
        method,
        signal,
        timeoutMs,
      );
      return result as T;
    } catch (error) {
      if (error instanceof RpcAbortError || error instanceof RpcTimeoutError) throw error;
      // 执行池配额满时服务端立刻回 busy（A0-5）：请求未执行，短退避重试即可，
      // 不该让用户看到一次瞬时繁忙就报「RPC 远程错误」。
      const busy = error instanceof Error && error.message.includes(SERVICE_BUSY_MARK);
      if (!busy || attempt >= BUSY_RETRY_DELAYS_MS.length) throw error;
      await sleep(BUSY_RETRY_DELAYS_MS[attempt] ?? 0, signal, method);
    }
  }
}

export function appVersion(): Promise<string> {
  return bridge().appVersion();
}

export function appPaths(): Promise<DataPaths> {
  return bridge().appPaths();
}

export function restartService(): Promise<void> {
  return bridge().restartService();
}

export function storageInfo(): Promise<StorageInfo> {
  return bridge().storageInfo();
}

export function migrateDataDir(target: string): Promise<MigrationResult> {
  return bridge().migrateDataDir(target);
}

export function dismissStorageHint(): Promise<void> {
  return bridge().dismissStorageHint();
}

export function relaunchApp(): Promise<void> {
  return bridge().relaunchApp();
}

export function pickFolder(): Promise<string | null> {
  return bridge().pickFolder();
}

export function pickAudioFile(): Promise<string | null> {
  return bridge().pickAudioFile();
}

export function pickAudioFiles(): Promise<string[]> {
  return bridge().pickAudioFiles();
}

export function pickVideoFile(): Promise<string | null> {
  return bridge().pickVideoFile();
}

/** 保存文本内容（原生保存框，默认文件名）；用户取消返回 null。 */
export function saveTextFile(defaultName: string, content: string): Promise<string | null> {
  return bridge().saveTextFile(defaultName, content);
}

/** 保存 JSON 文件（设置备份）；用户取消返回 null。 */
export function saveJsonFile(defaultName: string, content: string): Promise<string | null> {
  return bridge().saveJsonFile(defaultName, content);
}

/** 选择并读取 JSON 文件（设置备份导入）；取消返回 null。 */
export function pickJsonFile(): Promise<{ path: string; content: string } | null> {
  return bridge().pickJsonFile();
}

export function revealInFolder(path: string): Promise<RevealResult> {
  return bridge().revealInFolder(path);
}

/** 复制文件到指定目录（成品库批量「复制到…」）；同名不覆盖，逐文件报成败。 */
export function copyFiles(files: readonly string[], destDir: string): Promise<CopyFilesResult> {
  return bridge().copyFiles(files, destDir);
}

export function windowControl(action: 'minimize' | 'maximize-toggle' | 'close'): Promise<void> {
  return bridge().windowControl(action);
}

/** 本地媒体预览 URL（dramaclip:// 协议，主进程注册）。 */
export function mediaUrl(path: string): string {
  return `dramaclip://local/${encodeURIComponent(path)}`;
}

export function onServiceEvent(callback: (event: ServiceEvent) => void): () => void {
  return bridge().onServiceEvent(callback);
}

export const systemApi = {
  ping: (): Promise<PingResult> => rpc<PingResult>('system.ping'),
  health: (refresh = false): Promise<HealthResult> =>
    rpc<HealthResult>('system.health', refresh ? { refresh: true } : {}),
  /** 一次聚合同刻取本机健康 + CUDA + 本地运行环境（A0-4 削峰，重新检测单入口）。 */
  recheck: (refresh = false): Promise<RecheckResult> =>
    rpc<RecheckResult>('system.recheck', refresh ? { refresh: true } : {}),
} as const;

export const projectApi = {
  create: (name: string, sourcePath: string): Promise<Project> =>
    rpc<Project>('project.create', { name, source_path: sourcePath }),
  list: (): Promise<Project[]> => rpc<Project[]>('project.list'),
  /** remaining = 服务端时间预算收手后仍缺封面的条数（旧服务无此字段，undefined 即无欠账）。 */
  ensureCovers: (): Promise<{ ok: boolean; generated: number; remaining?: number }> =>
    rpc<{ ok: boolean; generated: number; remaining?: number }>('project.ensure_covers', {}),
  reorderEpisodes: (projectId: string, episodeIds: string[]): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('project.reorder_episodes', { project_id: projectId, episode_ids: episodeIds }),
  get: (projectId: string): Promise<ProjectGetResult> =>
    rpc<ProjectGetResult>('project.get', { project_id: projectId }),
  remove: (projectId: string): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('project.delete', { project_id: projectId }),
  rename: (projectId: string, name: string): Promise<Project> =>
    rpc<Project>('project.rename', { project_id: projectId, name }),
  duplicate: (projectId: string): Promise<Project> =>
    rpc<Project>('project.duplicate', { project_id: projectId }),
  scanEpisodes: (projectId: string): Promise<ScannedEpisode[]> =>
    rpc<ScannedEpisode[]>('project.scan_episodes', { project_id: projectId }),
  /** 项目级参数覆盖（K/转写档位/风格/字幕预设）；null 值 = 恢复该项全局默认。 */
  updateSettings: (
    projectId: string,
    settings: Record<string, unknown>,
  ): Promise<{ project_id: string; settings: Record<string, unknown> }> =>
    rpc<{ project_id: string; settings: Record<string, unknown> }>('project.update_settings', {
      project_id: projectId,
      settings,
    }),
  dashboardSummary: (): Promise<DashboardSummary> => rpc<DashboardSummary>('project.dashboard_summary'),
  /** 剧空间首屏聚合：只读、不调 LLM（端点挂了也照开）。 */
  overview: (projectId: string): Promise<ProjectOverview> =>
    rpc<ProjectOverview>('project.overview', { project_id: projectId }),
  /** 生成/重试剧集梗概：全案唯一会调 LLM 的一条，`force` 对应页面「重新生成」。 */
  overviewNarrative: (projectId: string, force = false): Promise<OverviewNarrative> =>
    rpc<OverviewNarrative>('project.overview_narrative', { project_id: projectId, force }),
  /** 生成/重生成项目故事线候选：分析批次收尾自动调，也供概览「重新生成」。 */
  overviewStorylines: (projectId: string, force = false): Promise<OverviewStorylines> =>
    rpc<OverviewStorylines>('project.overview_storylines', { project_id: projectId, force }),
  /** 绑定/解绑项目音色：null=解绑回旧三级回退（已导出的片子不会自动重跑）。 */
  setVoice: (projectId: string, profileId: string | null): Promise<VoiceBindResult> =>
    rpc<VoiceBindResult>('project.set_voice', {
      project_id: projectId,
      voice_profile_id: profileId,
    }),
} as const;

export const voiceApi = {
  /** 音色库列表：usable / referenced_by 由服务端算，前端不再自己判「能不能用」。 */
  list: (includeArchived = false): Promise<VoiceProfileView[]> =>
    rpc<VoiceProfileView[]>('voice.list', { include_archived: includeArchived }),
  /** 导入参考音：同内容复用老卡（reused=true）、同名不同内容加「（导入）」后缀、超 8MB 当场拒。
   *
   *  **这是界面唯一的「加嗓子」入口**：`voice.create` 没有内容摘要查重、也没有 8MB
   *  上限，直接调它会让同一段录音在库里长出两张卡（H2 门禁 1 的账：写动作必须有真
   *  调用方，反之没有调用方的写动作不该留在客户端）。预设卡的建卡留给 A-M4 内置卡再接。
   */
  importReference: (params: {
    path: string;
    engine: string;
    name?: string;
    lang?: string;
  }): Promise<VoiceImportResult> => rpc<VoiceImportResult>('voice.import', { ...params }),
  /** 改名 / 改语种。换声音必须新建 id——这里明确不接音频参数。 */
  update: (profileId: string, patch: { name?: string; lang?: string }): Promise<VoiceProfileView> =>
    rpc<VoiceProfileView>('voice.update', { profile_id: profileId, ...patch }),
  /** 归档（软删除）：被项目引用时回执里 referenced_by 会告诉你还有几个项目绑着。 */
  archive: (profileId: string): Promise<VoiceProfileView> =>
    rpc<VoiceProfileView>('voice.archive', { profile_id: profileId }),
  /** 从本剧提取：只建卡、不绑定。挑不到台词段会原话报原因，前端照抄即可。 */
  extractFromProject: (
    projectId: string,
    params: { name?: string; engine?: string } = {},
  ): Promise<VoiceProfileView> =>
    rpc<VoiceProfileView>('voice.extract_from_project', { project_id: projectId, ...params }),
  /** 项目旁白现状（绑了哪张 / 没绑时实际生效的声音）。 */
  projectState: (projectId: string): Promise<ProjectVoiceState> =>
    rpc<ProjectVoiceState>('voice.project_state', { project_id: projectId }),
} as const;

export const analysisApi = {
  /** forceRetranscribe：显式选集时的转写语义——缺省沿用强制重转写（旧前端兼容）；
   *  false=「分析选中集」轻路径，已 done 且源/语义都最新的选中集直接跳过。 */
  start: (
    projectId: string,
    episodeIds?: readonly string[],
    opts?: { forceRetranscribe?: boolean },
  ): Promise<{ job_id: string }> => {
    const params: Record<string, unknown> = { project_id: projectId };
    if (episodeIds) params.episode_ids = [...episodeIds];
    if (opts?.forceRetranscribe !== undefined) params.force_retranscribe = opts.forceRetranscribe;
    return rpc<{ job_id: string }>('analysis.start', params);
  },
  status: (jobId: string): Promise<AnalysisJobStatus> =>
    rpc<AnalysisJobStatus>('analysis.status', { job_id: jobId }),
  /** 取消回执诚实（P2-5）：不可中断/已终态如实 cancelling=false + reason，不谎报已取消。 */
  cancel: (jobId: string): Promise<{ job_id: string; cancelling: boolean; reason?: string }> =>
    rpc<{ job_id: string; cancelling: boolean; reason?: string }>('analysis.cancel', { job_id: jobId }),
  /** 角色真名映射（2.2）：mapping 缺席=读当前映射；带=校验后写（project.settings 单键）。 */
  speakerMapping: (
    projectId: string,
    mapping?: Record<string, string>,
  ): Promise<{ mapping: Record<string, string> }> =>
    rpc<{ mapping: Record<string, string> }>(
      'analysis.speaker_mapping',
      mapping === undefined ? { project_id: projectId } : { project_id: projectId, mapping },
    ),
  /** 自动识别人物（2.2）：逐集重提声纹 → 跨集对齐同一演员 → 按台词自动起名。
   *  分析作业收尾已自动增量跑；这个接口给「重建人物表」按钮和旧项目补跑用。 */
  rebuildSpeakers: (projectId: string): Promise<{ job_id: string }> =>
    rpc<{ job_id: string }>('analysis.rebuild_speakers', { project_id: projectId }),
  /** 剧集档案：读（无档案时 present=false）；stale 由服务端现算哈希判定。 */
  storyBible: (projectId: string): Promise<StoryBibleResult> =>
    rpc<StoryBibleResult>('analysis.story_bible', { project_id: projectId }),
  /** 剧集档案：按当前分析快照重算（骨架层，零 LLM；名字只来自人物映射或标签）。 */
  rebuildStoryBible: (projectId: string): Promise<StoryBibleResult> =>
    rpc<StoryBibleResult>('analysis.rebuild_story_bible', { project_id: projectId }),
  /** 故事理解与反推（只读）：读（无则 present=false），stale 由服务端现算哈希判定。 */
  storyUnderstanding: (projectId: string): Promise<StoryUnderstandingResult> =>
    rpc<StoryUnderstandingResult>('analysis.story_understanding', { project_id: projectId }),
  /** 故事理解：按当前分析快照重算并落库（确定性证据层，零 LLM）。 */
  rebuildStoryUnderstanding: (projectId: string): Promise<StoryUnderstandingResult> =>
    rpc<StoryUnderstandingResult>('analysis.rebuild_story_understanding', {
      project_id: projectId,
    }),
  /** 故事理解：导出 MD 报告 + JSON 到 exports/story/<剧名>/（只读产物）。 */
  exportStoryUnderstanding: (projectId: string): Promise<StoryUnderstandingExportResult> =>
    rpc<StoryUnderstandingExportResult>('analysis.export_story_understanding', {
      project_id: projectId,
    }),
  resyncSemantic: (projectId: string, episodeId: string): Promise<{ job_id: string }> =>
    rpc<{ job_id: string }>('analysis.resync_semantic', {
      project_id: projectId,
      episode_id: episodeId,
    }),
    /** 角色术语表（F 线）：无 aliases=读表 + 全剧标签清单；带=**只存表、不动映射**
   *  （先勾名字存草稿，看清影响再 apply）。 */
  speakerAliasTable: (
    projectId: string,
    aliases?: Record<string, string>,
  ): Promise<SpeakerAliasTableResult> =>
    rpc<SpeakerAliasTableResult>(
      'analysis.speaker_alias_table',
      aliases === undefined ? { project_id: projectId } : { project_id: projectId, aliases },
    ),
  /** 改名影响预览（不落库）：哪几集、多少句、会覆盖谁、会不会把两个人并成一个。 */
  speakerRenamePreview: (
    projectId: string,
    aliases: Record<string, string>,
  ): Promise<SpeakerRenamePreview> =>
    rpc<SpeakerRenamePreview>('analysis.speaker_rename_preview', {
      project_id: projectId,
      aliases,
    }),
  /** 一次应用（原子）：只写称呼键，ASR 原文零改动；档案不重算，过期由哈希现算。 */
  speakerRenameApply: (
    projectId: string,
    aliases: Record<string, string>,
  ): Promise<SpeakerRenameApplied> =>
    rpc<SpeakerRenameApplied>('analysis.speaker_rename_apply', {
      project_id: projectId,
      aliases,
    }),
  /** 全篇命名建议列表；status 缺省返回全部裁决状态。 */
  characterSuggestions: (
    projectId: string,
    status?: 'pending' | 'adopted' | 'dismissed',
  ): Promise<{ suggestions: CharacterSuggestion[] }> =>
    rpc<{ suggestions: CharacterSuggestion[] }>('analysis.character_suggestions', {
      project_id: projectId,
      ...(status ? { status } : {}),
    }),
  /** 扫描所有已分析集，重算待确认建议（不写映射）。 */
  characterResolve: (projectId: string): Promise<CharacterResolveResult> =>
    rpc<CharacterResolveResult>('analysis.character_resolve', { project_id: projectId }),
  /** 云端大模型跨集全篇角色消解，与规则证据融合后返回待确认建议（可能较慢）。 */
  characterResolveAi: (projectId: string): Promise<CharacterResolveResult> =>
    rpc<CharacterResolveResult>('analysis.character_resolve_ai', { project_id: projectId }),
  /** 采纳建议：精确写「集|标签」映射并由后端重建故事档案；allPending=一键采纳全部。 */
  characterAdopt: (
    projectId: string,
    params: { keys?: readonly string[]; allPending?: boolean },
  ): Promise<CharacterAdoptResult> =>
    rpc<CharacterAdoptResult>('analysis.character_adopt', {
      project_id: projectId,
      ...(params.keys ? { keys: [...params.keys] } : {}),
      all_pending: params.allPending ?? false,
    }),
  /** 忽略建议：只改裁决状态，不写映射。 */
  characterDismiss: (
    projectId: string,
    keys: readonly string[],
  ): Promise<CharacterDismissResult> =>
    rpc<CharacterDismissResult>('analysis.character_dismiss', {
      project_id: projectId,
      keys: [...keys],
    }),
  results: (projectId: string): Promise<AnalysisResults> =>
    rpc<AnalysisResults>('analysis.results', { project_id: projectId }),
  /** 按集分拆：集列表摘要（只拉数字不拉台词，首屏毫秒级）。 */
  episodes: (projectId: string): Promise<Pick<AnalysisResults, 'episodes'>> =>
    rpc<Pick<AnalysisResults, 'episodes'>>('analysis.episodes', {
      project_id: projectId,
    }),
  /** 按集分拆：单集详情（ASR/高光/冲突/画面轨）——点开才拉，KB 级。
   *  返回的是该集自己的列表，不是 results 那种按集号的映射。 */
  episodeDetail: (episodeId: string): Promise<EpisodeDetailResult> =>
    rpc<EpisodeDetailResult>('analysis.episode_detail', { episode_id: episodeId }),
  /** 全部已分析集一次性导出：逐集 SRT + 合并全剧台词 TXT，产物在 data/exports/transcripts/。 */
  exportTranscripts: (projectId: string): Promise<ExportTranscriptsResult> =>
    rpc<ExportTranscriptsResult>('analysis.export_transcripts', { project_id: projectId }),
} as const;

/** 作品库筛选（09-10 #30「筛选·自检通过」）；'all' 只在界面层存在，不发服务端。 */
export type WorksFilter = 'passed' | 'failed' | 'partial' | 'unchecked';

/** 作品库：跨项目已完成成片。 */
export function listWorks(limit = 60, state?: WorksFilter): Promise<WorksItem[]> {
  return rpc<WorksItem[]>('export.list_works', state === undefined ? { limit } : { limit, state });
}

export const narrationApi = {
  /** 阶段①：AI 模式推荐（随项目缓存；refresh=true 忽略缓存重算）。 */
  recommendModes: (projectId: string, refresh = false): Promise<ModeRecommendation> =>
    rpc<ModeRecommendation>('narration.recommend_modes', { project_id: projectId, refresh }),
  /** 规划队列：最近的 LLM 往返留痕（新→旧）。 */
  llmTraces: (limit = 30): Promise<LlmTraceListResult> =>
    rpc<LlmTraceListResult>('narration.llm_traces', { limit }),
  /** 读一份往返留痕原文（system/user/attempts）。 */
  planTrace: (name: string): Promise<PlanTraceResult> =>
    rpc<PlanTraceResult>('narration.plan_trace', { name }),
  /** 阶段③：为选中模式各产出 K 条角度互异的方案，只规划不渲染。
   * promo_tasks 可多选：每个目标各出 K 条（旧版单值 promo_task 服务端仍兼容）。 */
  planVariants: (
    projectId: string,
    modes: NarrationMode[],
    k?: number,
    excludePlanIds?: string[],
    promoTasks?: PromoTask[],
    options?: {
      episodeIds?: readonly string[] | null;
      rawOptions?: {
        target_duration_s?: number | null;
        source_mode?: 'auto' | 'cross' | 'single';
        avoid_history?: boolean;
      };
      /** 本次规划的证据校验覆盖（仅本作业，不写全局设置）；空/不传=跟随设置。 */
      evidence?: {
        mode?: 'strict' | 'loose' | 'warn';
        threshold?: number;
        min_quotes?: number;
      };
    },
  ): Promise<PlanVariantsResult> =>
    rpc<PlanVariantsResult>('narration.plan_variants', {
      project_id: projectId,
      modes,
      k,
      ...(excludePlanIds ? { exclude_plan_ids: excludePlanIds } : {}),
      ...(promoTasks && promoTasks.length > 0 ? { promo_tasks: promoTasks } : {}),
      ...(options?.episodeIds && options.episodeIds.length > 0
        ? { episode_ids: [...options.episodeIds] }
        : {}),
      ...(options?.rawOptions ? { raw_options: options.rawOptions } : {}),
      ...(options?.evidence && Object.keys(options.evidence).length > 0
        ? { evidence: options.evidence }
        : {}),
    }),
  /** 草稿配音：调方案时用快引擎（edge / audio.cpp 预置音色）秒级出音；不是成片音，出片仍走 tts.engine。
   *  narrationIds 给了只做那几段（单句试听）。 */
  draftAudio: (
    planId: string,
    narrationIds?: string[],
    engine?: string,
  ): Promise<NarrationDraftResult> =>
    rpc<NarrationDraftResult>('narration.draft_audio', {
      plan_id: planId,
      ...(narrationIds && narrationIds.length > 0 ? { narration_ids: narrationIds } : {}),
      ...(engine ? { engine } : {}),
    }),
  listStyles: (): Promise<StyleInfo[]> => rpc<StyleInfo[]>('narration.list_styles', {}),
  getPlan: (planId: string): Promise<PlanDetail> =>
    rpc<PlanDetail>('narration.get_plan', { plan_id: planId }),
  /** 不给 batchId 取全项目，给了只取那一组（规划完只显示本次产物）。 */
  listPlans: (projectId: string, batchId?: string): Promise<NarrationPlan[]> =>
    rpc<NarrationPlan[]>('narration.list_plans', {
      project_id: projectId,
      ...(batchId ? { batch_id: batchId } : {}),
    }),
  /** 工作台 KPI「待审查方案」：各剧最新一批方案里未提交过渲染的条数（服务端聚合）。 */
  pendingReview: (): Promise<PendingReviewResult> =>
    rpc<PendingReviewResult>('narration.pending_review', {}),
} as const;

export const subtitleApi = {
  /** 内封字幕预设目录（subtitle.list_presets）：设置页「字幕」分区的选项源。 */
  listPresets: (): Promise<SubtitlePresetInfo[]> =>
    rpc<SubtitlePresetInfo[]>('subtitle.list_presets', {}),
  /** 平台 UI 安全区遮罩几何（推断值，待真机校验）：预览叠层的唯一数据源。 */
  safeZone: (): Promise<SafeZoneMask> => rpc<SafeZoneMask>('subtitle.safe_zone', {}),
} as const;

/** 导出提交的可选人工放行参数（质量门未达标/未测时需确认；不绕过 L0 硬伤）。 */
export interface ExportForceOptions {
  readonly forceQualityHold?: boolean;
  readonly overrideReason?: string;
}

const forcePayload = (options?: ExportForceOptions): Record<string, unknown> => ({
  ...(options?.forceQualityHold === true ? { force_quality_hold: true } : {}),
  ...(options?.overrideReason ? { override_reason: options.overrideReason } : {}),
});

/** AI 备选封面候选：模型、提示词、AI 生成标记与安全区校验结果。 */
export interface AiCoverCandidate {
  readonly id: string;
  readonly path: string;
  readonly prompt: string;
  readonly model: string;
  readonly ai_generated: boolean;
  readonly safe_zone?: { readonly ratio: readonly number[]; readonly size: readonly number[]; readonly pass: boolean };
  readonly note?: string;
}

/** AI 备选封面清单：ready 时含两版候选，selected 为已选用 id（null 未选）。 */
export interface AiCoversManifest {
  readonly status: 'ready' | 'disabled' | 'pending' | 'skipped';
  readonly reason?: string;
  readonly candidates: readonly AiCoverCandidate[];
  readonly selected?: string | null;
  readonly model?: string;
  readonly provider?: string;
  readonly skipped?: readonly { readonly id: string; readonly reason: string }[];
}

export interface PlatformCoversResult {
  readonly ok: boolean;
  readonly covers: Record<string, string>;
  readonly skipped: Record<string, string>;
  readonly ai_covers?: AiCoversManifest;
}

export type PlatformCoversAction = 'generate' | 'ai_covers' | 'select_ai_cover';

export const exportApi = {
  submit: (planIds: string[], options?: ExportForceOptions): Promise<ExportSubmitResult> =>
    rpc<ExportSubmitResult>('export.submit', { plan_ids: planIds, ...forcePayload(options) }),
  /** 一键出样片：服务端选第一条可导出方案并提交，在途导出幂等复用。 */
  quickCut: (projectId: string, planIds: string[]): Promise<QuickCutResult> =>
    rpc<QuickCutResult>('export.quick_cut', { project_id: projectId, plan_ids: planIds }),
  /** 批量自动导出：服务端按上限串行提交，并做在途判重、近重复软闸与音色/内容守卫。 */
  autoBatch: (
    projectId: string,
    params: { planIds?: string[]; batchId?: string; maxExports: number },
  ): Promise<AutoBatchResult> =>
    rpc<AutoBatchResult>('export.auto_batch', {
      project_id: projectId,
      ...(params.batchId ? { batch_id: params.batchId } : {}),
      ...(params.planIds ? { plan_ids: params.planIds } : {}),
      max_exports: params.maxExports,
    }),
  retry: (
    exportId: string,
    options?: ExportForceOptions,
  ): Promise<{ job_id: string; export_id: string }> =>
    rpc<{ job_id: string; export_id: string }>('export.retry', {
      export_id: exportId,
      ...forcePayload(options),
    }),
  list: (projectId: string): Promise<ExportJob[]> =>
    rpc<ExportJob[]>('export.list', { project_id: projectId }),
  ensureCovers: (limit = 200): Promise<{ ok: boolean; generated: number }> =>
    rpc<{ ok: boolean; generated: number }>('export.ensure_covers', { limit }),
  /** 逐平台封面重裁（小红书 3:4/B站 16:10/视频号 6:7）；action 可读取或选用 AI 备选封面。 */
  platformCovers: (
    exportId: string,
    options?: { action?: PlatformCoversAction; coverId?: string },
  ): Promise<PlatformCoversResult> =>
    rpc<PlatformCoversResult>('export.platform_covers', {
      export_id: exportId,
      ...(options?.action ? { action: options.action } : {}),
      ...(options?.coverId !== undefined ? { cover_id: options.coverId } : {}),
    }),
  get: (exportId: string): Promise<ExportJob> =>
    rpc<ExportJob>('export.get', { export_id: exportId }),
  /** 删除成片（§3.4）：服务端把文件移入 .trash/<日期>/ 后删记录；missing=盘上已缺的文件。 */
  delete: (exportId: string): Promise<{ ok: boolean; trashed: string[]; missing: string[] }> =>
    rpc<{ ok: boolean; trashed: string[]; missing: string[] }>('export.delete', { export_id: exportId }),
  /** 发布数据录入（W8）：data=null 清除。 */
  setPublishData: (
    exportId: string,
    data: {
      platform: string;
      plays: number;
      retention_pct: number;
      likes?: number | null;
      shares?: number | null;
      retention_3s?: number | null;
      video_id?: string | null;
      published_at?: string | null;
      /** 五个对账维度（W14·条件③），只记录不做对账逻辑。 */
      task_ref?: string | null;
      drama_name?: string | null;
      pack_version?: string | null;
      publish_account?: string | null;
      settlement_amount?: number | null;
    } | null,
  ): Promise<{ ok: boolean; publish_data: PublishData | null }> =>
    rpc<{ ok: boolean; publish_data: PublishData | null }>('export.set_publish_data', {
      export_id: exportId,
      data,
    }),
  /** harness 只读聚合报告（批二）：维度聚合 + 健康线。 */
  publishReport: (dimension: string): Promise<PublishReport> =>
    rpc<PublishReport>('export.publish_report', { dimension }),
  /** A/B 对照组四态（批二#6）。 */
  abReport: (projectId?: string): Promise<AbReport> =>
    rpc<AbReport>('export.ab_report', projectId === undefined ? {} : { project_id: projectId }),
  /** 本剧历史回流建议（只读、只建议不调权）：中位完播最高的模式与母题。 */
  performanceHint: (projectId: string): Promise<PerformanceHint> =>
    rpc<PerformanceHint>('export.performance_hint', { project_id: projectId }),
  /** 历史成片补测四项自检（job 化）；给 exportIds 则重测指定条目。 */
  selfcheck: (
    exportIds?: string[],
    limit?: number,
  ): Promise<{ ok: boolean; job_id: string | null; queued: number }> =>
    rpc<{ ok: boolean; job_id: string | null; queued: number }>(
      'export.selfcheck',
      exportIds === undefined
        ? limit === undefined ? {} : { limit }
        : { export_ids: exportIds },
    ),
} as const;

export const titlesApi = {
  generate: (planId: string): Promise<{ titles: TitleCandidate[]; caption: string | null; tags: string[] }> =>
    rpc<{ titles: TitleCandidate[]; caption: string | null; tags: string[] }>(
      'narration.generate_titles', { plan_id: planId }),
  update: (planId: string, titles: TitleCandidate[]): Promise<{ titles: TitleCandidate[] }> =>
    rpc<{ titles: TitleCandidate[] }>('narration.update_titles', { plan_id: planId, titles }),
  publishPack: (planId: string): Promise<PlatformPack> =>
    rpc<PlatformPack>('narration.publish_pack', { plan_id: planId }),
  setCta: (planId: string, ctaId: string | null): Promise<SetCtaResult> =>
    rpc<SetCtaResult>('narration.set_cta', { plan_id: planId, cta_id: ctaId }),
} as const;


/** models.import_records 的返回：登记本 + 读坏了的原因原文——坏了不等于空。 */
export interface ImportRecordsResult {
  readonly records: ImportRecord[];
  readonly error: string;
}

/** 运行时安装状态（audio.cpp / llama.cpp 同形）。 */
export interface RuntimeStatus {
  installed: boolean;
  exe: string;
  tag: string;
  variant: string;
  files: string[];
  recommended_variant?: string;
  /** 本机应装变体的版本号与需下载归档（供离线包提示，旧后端可能不返回）。 */
  target_version?: string;
  target_files?: string[];
}

/** 语音运行时可选变体；缺省由后端按显卡自动选。 */
export type AudiocppVariant = 'cuda133' | 'cuda124' | 'vulkan' | 'cpu';

/** 视觉运行时可选变体；缺省由后端按显卡自动选。 */
export type LlamaVariant = 'cuda135' | 'cuda124' | 'vulkan' | 'cpu';

/** 本地离线包导入结果（audio.cpp / llama.cpp 共用）。 */
export interface RuntimeImportResult {
  dir: string;
  variant: string;
  tag: string;
  variant_reason: string;
}

/** audio.cpp / llama.cpp 共用的运行时 RPC 形状。 */
export interface RuntimeApi<V extends string> {
  status: () => Promise<RuntimeStatus>;
  install: (variant?: V) => Promise<{ job_id: string }>;
  importLocal: (path: string) => Promise<RuntimeImportResult>;
}

function createRuntimeApi<V extends string>(
  statusMethod: string,
  installMethod: string,
  component: string,
): RuntimeApi<V> {
  return {
    status: () => rpc<RuntimeStatus>(statusMethod, {}),
    install: (variant) =>
      rpc<{ job_id: string }>(installMethod, variant ? { variant } : {}),
    importLocal: (path) =>
      rpc<RuntimeImportResult>('models.runtime_import_local', { component, path }),
  };
}

/** 语音运行时（audio.cpp）：变体按显卡自动选，安装走作业模式。 */
export const audiocppRuntimeApi: RuntimeApi<AudiocppVariant> = createRuntimeApi(
  'models.audiocpp_status',
  'models.audiocpp_install',
  RUNTIME_COMPONENT_AUDIO,
);

/** 视觉推理运行时（llama.cpp）：变体按显卡自动选，安装走作业模式。 */
export const llamaRuntimeApi: RuntimeApi<LlamaVariant> = createRuntimeApi(
  'models.llama_status',
  'models.llama_install',
  RUNTIME_COMPONENT_LLAMA,
);


/** 配乐域（bgm）：ACE-Step 本地 BGM 生成 + 曲库清单/重扫。 */
export const bgmApi = {
  generate: (req: BgmGenerateRequest): Promise<{ job_id: string }> =>
    rpc<{ job_id: string }>('bgm.generate', req as unknown as Record<string, unknown>),
  rescan: (): Promise<BgmRescanResult> => rpc<BgmRescanResult>('bgm.rescan', {}),
  importTracks: (req: BgmImportRequest): Promise<BgmImportResult> =>
    rpc<BgmImportResult>('bgm.import', req as unknown as Record<string, unknown>),
  library: (): Promise<BgmLibrary> => rpc<BgmLibrary>('bgm.library', {}),
  runtimeStatus: (): Promise<BgmRuntimeStatus> => rpc<BgmRuntimeStatus>('bgm.runtime_status', {}),
} as const;

export const modelsApi = {
  list: (): Promise<ModelInfo[]> => rpc<ModelInfo[]>('models.list'),
  download: (modelId: string, source?: string, force?: boolean): Promise<{ job_id: string }> => {
    const params: Record<string, unknown> = { model_id: modelId };
    if (source !== undefined) params.source = source;
    if (force === true) params.force = true;
    return rpc<{ job_id: string }>('models.download', params);
  },
  /** 清理中断残留（*.incomplete）：删除范围与体检「中断残留」判据同一条，不碰已完成权重。 */
  cleanResidue: (modelId: string): Promise<{ removed: number; freed_bytes: number }> =>
    rpc<{ removed: number; freed_bytes: number }>('models.clean_residue', { model_id: modelId }),
  /** 登记路径外的同名多余副本（只读）：确认弹窗要展示全路径与实占体积再让删。 */
  orphanList: (modelId: string): Promise<OrphanCopy[]> =>
    rpc<OrphanCopy[]>('models.orphan_list', { model_id: modelId }),
  /** 删除一条多余副本：只接受 orphanList/体检 paths 白名单内的路径，名单外服务端拒绝。 */
  cleanOrphan: (modelId: string, path: string): Promise<{ ok: boolean; removed: string; freed_bytes: number }> =>
    rpc<{ ok: boolean; removed: string; freed_bytes: number }>('models.clean_orphan', { model_id: modelId, path }),
  /** 资产体检：给 id 报那一项，不给则批量报所有已落盘的（只读，不改文件）。 */
  verify: (modelId?: string): Promise<VerifyReport[]> =>
    rpc<VerifyReport[]>('models.verify', modelId === undefined ? {} : { model_id: modelId }),
  remove: (modelId: string): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('models.delete', { model_id: modelId }),
  /** 导入向导第 ② 步：只读识别与体检，不落盘也不写登记。 */
  inspectImport: (path: string): Promise<ImportInspection> =>
    rpc<ImportInspection>('models.import_inspect', { path }),
  /** 第 ③ 步：GB 级复制是长活，走作业；进度与收尾看 jobs.get。 */
  commitImport: (payload: Record<string, string | boolean>): Promise<{ job_id: string }> =>
    rpc<{ job_id: string }>('models.import_commit', payload),
  /** 「本地导入」登记本：清单外的资产只在这里，不占资产库的内置行。 */
  importRecords: (): Promise<ImportRecordsResult> => rpc<ImportRecordsResult>('models.import_records'),
  /** 撤销一条外部登记：业主自己的文件一个字节都不动。 */
  forgetImport: (path: string): Promise<{ ok: boolean; path: string }> =>
    rpc<{ ok: boolean; path: string }>('models.import_forget', { path }),
} as const;

/** 配音试听：服务端合成一句短句并回本机路径，播放走 mediaUrl。 */
export const ttsApi = {
  /** profileId：按音色卡试听——听到的正是出片会用的那把嗓子（服务端同一个解析函数）。 */
  preview: (engine: string, voice: string, profileId = ''): Promise<TtsPreviewResult> =>
    rpc<TtsPreviewResult>('tts.preview', {
      engine,
      voice,
      ...(profileId === '' ? {} : { profile_id: profileId }),
    }),
  cleanReference: (path: string, mode: 'separate' | 'fast' = 'separate'): Promise<TtsCleanReferenceResult> =>
    rpc<TtsCleanReferenceResult>('tts.clean_reference', { path, mode }),
  /** 从剧集自动提取主角参考音色并设为 IndexTTS 参考（无需手动找 wav）。 */
  autoVoice: (): Promise<TtsAutoVoiceResult> => rpc<TtsAutoVoiceResult>('tts.auto_voice', {}),
} as const;

/** 工具箱：文案提取（异步作业）与长文文字转语音。 */
export const toolsApi = {
  extractStart: (videoPath: string): Promise<ToolsExtractStartResult> =>
    rpc<ToolsExtractStartResult>('tools.extract_start', { video_path: videoPath }),
  getResult: (jobId: string): Promise<ToolsGetResultResult> =>
    rpc<ToolsGetResultResult>('tools.get_result', { job_id: jobId }),
  asrStart: (audioPath: string): Promise<ToolsExtractStartResult> =>
    rpc<ToolsExtractStartResult>('tools.asr_start', { media_path: audioPath }),
  rewrite: (text: string, style: 'paraphrase' | 'card'): Promise<ToolsRewriteResult> =>
    rpc<ToolsRewriteResult>('tools.rewrite', { text, style }),
  /** 长文合成；profileId 非空时按资源库音色卡出声（服务端解析链与试听/出片同源）。 */
  tts: (text: string, opts?: { profileId?: string }): Promise<ToolsTtsResult> =>
    rpc<ToolsTtsResult>('tools.tts', {
      text,
      ...(opts?.profileId ? { profile_id: opts.profileId } : {}),
    }),
  usage: (): Promise<ToolsUsageResult> => rpc<ToolsUsageResult>('tools.usage'),
  cleanup: (): Promise<ToolsCleanupResult> => rpc<ToolsCleanupResult>('tools.cleanup'),
} as const;

/** 能力层自检（§10.3）：校验=文件层，自检=能力层，两者都过才叫 ready。 */
export const enginesApi = {
  /** 本地资产给 modelId，云端域给 domain；同步 RPC，ASR 在 CPU 上可能十几秒。 */
  selftest: (target: { modelId?: string; domain?: string }): Promise<SelftestResult> =>
    rpc<SelftestResult>(
      'engines.selftest',
      target.modelId !== undefined ? { model_id: target.modelId } : { domain: target.domain ?? '' },
    ),
  /** 历史自检账本：就绪口径的能力层那一半，重启不丢。 */
  selftestResults: (): Promise<SelftestResults> =>
    rpc<SelftestResults>('engines.selftest_results'),
} as const;

export const jobsApi = {
  list: (limit: number, activeOnly = false): Promise<JobsListResult> =>
    rpc<JobsListResult>('jobs.list', activeOnly ? { limit, active_only: true } : { limit }),
  /** 单只作业的当下状态：导入这类长活的收尾只有作业自己知道。 */
  get: (jobId: string): Promise<{ job: JobInfo }> => rpc<{ job: JobInfo }>('jobs.get', { job_id: jobId }),
  cancel: (jobId: string): Promise<{ job_id: string; cancelling: boolean; reason?: string }> =>
    rpc<{ job_id: string; cancelling: boolean; reason?: string }>('jobs.cancel', { job_id: jobId }),
  /** 清空已结束（完成/失败/取消）的任务记录；在跑与排队中的不动。 */
  clearFinished: (): Promise<{ deleted: number }> => rpc<{ deleted: number }>('jobs.clear_finished', {}),
} as const;

export const settingsApi = {
  get: (): Promise<Record<string, string>> => rpc<Record<string, string>>('settings.get'),
  update: (values: Record<string, string>): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('settings.update', { values }),
} as const;

/** 可编辑 LLM 提示词（覆盖存 settings，重置回代码默认）。 */
export const promptsApi = {
  list: (): Promise<PromptsListResult> => rpc<PromptsListResult>('prompts.list'),
  save: (key: string, text: string): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('prompts.save', { key, text }),
  reset: (key: string): Promise<{ ok: boolean }> => rpc<{ ok: boolean }>('prompts.reset', { key }),
} as const;

/** 模式卡元数据（0.2.9 A 批）：合并视图在服务端，改卡名/副标题/显隐/排序走这里。 */
export const modesApi = {
  list: (): Promise<ModesMetaListResult> => rpc<ModesMetaListResult>('modes.meta.list'),
  update: (patch: ModesMetaUpdateParams): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('modes.meta.update', { ...patch }),
  reset: (mode: string): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('modes.meta.reset', { mode }),
} as const;

/** 模式变体（0.2.9 C 批）：内置模式 + 槽位文案覆盖 = 一张新卡；归档是软下架。 */
export const modesTemplateApi = {
  create: (params: ModesTemplateCreateParams): Promise<ModesTemplateCreatedResult> =>
    rpc<ModesTemplateCreatedResult>('modes.template.create', { ...params }),
  update: (params: ModesTemplateUpdateParams): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('modes.template.update', { ...params }),
  archive: (params: ModesTemplateArchiveParams): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('modes.template.archive', { ...params }),
  /** 套用模板：把它带的出片参数写进全局（Path①）。返回实际改动的键，供改动预览。 */
  apply: (mode: string): Promise<{ ok: boolean; applied: string[] }> =>
    rpc<{ ok: boolean; applied: string[] }>('modes.template.apply', { mode }),
  /** 恢复出厂：按工厂基线回填/删除被模板改过的全局配置。 */
  resetGlobal: (): Promise<{ ok: boolean; restored: string[] }> =>
    rpc<{ ok: boolean; restored: string[] }>('modes.template.reset_global', {}),
  /** 复制一张模板（内置模板卡或用户模板）为新用户模板。 */
  duplicate: (params: ModesTemplateDuplicateParams): Promise<ModesTemplateCreatedResult> =>
    rpc<ModesTemplateCreatedResult>('modes.template.duplicate', { ...params }),
  /** 导出一张模板为版本化 JSON 载荷（与导入共用字段形状）。 */
  exportTemplate: (mode: string): Promise<ModesTemplateExportResult> =>
    rpc<ModesTemplateExportResult>('modes.template.export', { mode }),
  /** 导入一张模板 JSON：服务端走同一 schema 清洗与校验。 */
  importTemplate: (template: Readonly<Record<string, unknown>>): Promise<ModesTemplateCreatedResult> =>
    rpc<ModesTemplateCreatedResult>('modes.template.import', { template }),
  /** 把一条已有方案的模板快照另存为新的用户模板。 */
  fromPlan: (params: ModesTemplateFromPlanParams): Promise<ModesTemplateCreatedResult> =>
    rpc<ModesTemplateCreatedResult>('modes.template.from_plan', { ...params }),
  /** 保存前干跑校验：不写库，返回清洗后的模板与问题列表。 */
  validateTemplate: (params: ModesTemplateValidateParams): Promise<ModesTemplateValidateResult> =>
    rpc<ModesTemplateValidateResult>('modes.template.validate', { ...params }),
} as const;

/** 引擎配置（云端/服务端点多实例，单启用）。 */
export const engineConfigsApi = {
  list: (domain: string): Promise<{ configs: EngineConfig[] }> =>
    rpc<{ configs: EngineConfig[] }>('engine_configs.list', { domain }),
  create: (input: {
    domain: string;
    name: string;
    base_url: string;
    api_key: string;
    model: string;
    enable?: boolean;
  }): Promise<EngineConfig> => rpc<EngineConfig>('engine_configs.create', input),
  update: (input: {
    id: string;
    name: string;
    base_url: string;
    api_key: string;
    model: string;
  }): Promise<EngineConfig> => rpc<EngineConfig>('engine_configs.update', input),
  remove: (id: string): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('engine_configs.delete', { id }),
  enable: (id: string): Promise<EngineConfig> =>
    rpc<EngineConfig>('engine_configs.enable', { id }),
  /** 切回本地引擎：清空该域全部云端配置启用（选本地模型时与设置键写入同用）。 */
  enableLocal: (domain: string): Promise<{ ok: boolean }> =>
    rpc<{ ok: boolean }>('engine_configs.enable', { domain, local: true }),
  test: (input: {
    domain?: string;
    /** 已存配置：带 id 且 api_key 留空=服务端用库中现值（出参不再含明文 key） */
    id?: string;
    base_url: string;
    api_key: string;
    model: string;
  }): Promise<{ ok: boolean; latency_s?: number; error?: string }> =>
    rpc('engine_configs.test', input),
  models: (input: {
    domain: string;
    id?: string;
    base_url: string;
    api_key: string;
  }): Promise<{
    ok: boolean;
    models: readonly { id: string; name?: string; capabilities?: readonly string[] }[];
    error?: string | null;
  }> => rpc('engine_configs.models', input),
} as const;
