/**
 * 资产状态：把 models.list（engine_ready / status / size_bytes）、models.verify 的体检结论、
 * engines.selftest 的自检账本与 models.import_records 的登记项折算成 UI 语言。
 * 这里不出现任何「写死的就绪」——页面上每句「就绪 / 缺模型 / 不完整 / 待接入」
 * 都能回溯到这几个接口的字段。
 *
 * 就绪口径（§10.1）：**校验通过 + 自检通过**，两层缺一不可——文件在 ≠ 能推。
 */
import type {
  ComputeReport,
  ImportRecord,
  ModelInfo,
  SelftestResult,
  SelftestResults,
  VerifyReport,
} from '@dramaclip/protocol';
import type { ModelDownloadState } from '../../stores/ui';

export type Reports = ReadonlyMap<string, VerifyReport>;

export type AssetState =
  | 'ready'
  | 'untested'
  | 'unverified'
  | 'incomplete'
  | 'missing'
  | 'reserve'
  | 'unsupported'
  /** 后端状态是 ready，但最近一次真实运行没跑通——展示层降级，见 displayState。 */
  | 'failed';

export type EngineTab = 'asr' | 'tts' | 'llm' | 'vision' | 'music';

/** 资产类型 → 它自己的域：待办「定位」不能再把所有非 ASR 都送去配音页。 */
const TAB_OF_KIND: Readonly<Record<string, EngineTab>> = {
  asr: 'asr',
  tts: 'tts',
  vision: 'vision',
  music: 'music',
  llm: 'llm',
};

const LABEL: Record<AssetState, string> = {
  ready: '就绪',
  untested: '待自检',
  unverified: '未校验',
  incomplete: '不完整',
  missing: '缺模型',
  reserve: '待接入',
  unsupported: '不支持自检',
  failed: '上次没跑通',
};

export function reportsOf(list: readonly VerifyReport[]): Reports {
  return new Map(list.map((item) => [item.model_id, item]));
}

export function reportFor(reports: Reports, modelId: string): VerifyReport | undefined {
  return reports.get(modelId);
}

/** 状态判定：未接入优先（装了也不能生效），其次落盘态，再文件层校验，最后能力层自检。 */
export function assetState(
  model: ModelInfo,
  report: VerifyReport | undefined,
  selftest?: SelftestResult,
): AssetState {
  if (!model.engine_ready) return 'reserve';
  if (model.status !== 'installed') return 'missing';
  if (report === undefined) return 'unverified';
  if (!report.ok) return 'incomplete';
  if (model.selftest_supported === false) return 'unsupported';
  // 校验过了还差能力层：没跑过自检或自检没过都不许叫「就绪」（§10.3）。
  return selftest?.ok === true ? 'ready' : 'untested';
}

export function stateLabel(state: AssetState): string {
  return LABEL[state];
}

/**
 * 「就绪」旁边那句：说**你用过它没有**，而不是再声明一遍「还没证明能用」。
 *
 * 上一版写成「就绪 · 还没真跑过」，等于一句话里一边保证能用、一边声明没证据，
 * 读着自相矛盾。拆开说就不别扭了：状态词只说这件资产的层级（文件 + 加载验过），
 * 旁注只说你对它做过什么——没试听过 / 12 分钟前合成过。
 */
export function usageNote(model: ModelInfo, nowMs: number): string {
  const run = model.last_run;
  if (run === undefined) return '还没试听过';
  const ago = humanAgo(run.ts, nowMs);
  return run.ok ? `${ago}合成过` : `${ago}没跑通`;
}

/**
 * 展示用的状态词：只有真跑挂过才降级——那时「就绪」是在替一次失败打掩护。
 * 没跑过不降级：文件与加载都验过了，第一次出片本来就是用它。
 */
export function displayState(model: ModelInfo, state: AssetState): AssetState {
  if (state === 'ready' && model.last_run !== undefined && !model.last_run.ok) return 'failed';
  return state;
}

/** 毫秒时间戳 → 「12 分钟前」这类人话；一分钟内给「刚刚」。 */
export function humanAgo(tsMs: number, nowMs: number): string {
  const minutes = Math.floor(Math.max(0, nowMs - tsMs) / 60_000);
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${String(minutes)} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${String(hours)} 小时前`;
  return `${String(Math.floor(hours / 24))} 天前`;
}

/**
 * 算力回执的人话：说「实际用了什么」，回退必带原因。
 * 只有报告过的才显示——unknown 不点绿、不编造。
 */
export function computeLabel(report?: ComputeReport | null): string | undefined {
  if (report === undefined || report === null) return undefined;
  if (report.component === 'video.encode') {
    return report.fallback
      ? `已回退 ${report.actual}：${report.reason}`
      : `编码：${report.actual}`;
  }
  if (report.fallback) return `已回退 CPU：${report.reason}`;
  if (report.resolved === 'unsupported') return `此卡不支持（${report.reason}）`;
  if (report.actual === 'cuda') return `本次实际：GPU（${report.device}）`;
  if (report.actual === 'dml') return '本次实际：GPU（DirectML）';
  if (report.actual === 'cpu') return '本次实际：CPU';
  if (report.actual === 'cloud') return '本次实际：云端';
  return undefined;
}

/** 环节名：一个任务挂多条回执时才用得上（分析任务 = 转写 + 画面理解）。 */
const STAGE_NAMES: readonly (readonly [prefix: string, stage: string])[] = [
  ['asr.', '转写'],
  ['vision.', '画面理解'],
];

/**
 * 任务行的算力摘要：单条回执沿用 computeLabel 原话；多条时给已登记环节的回执
 * 标上环节名——否则两条「本次实际：GPU」并排分不清谁是谁。
 */
export function computeSummary(reports: readonly ComputeReport[]): string {
  const multi = reports.length > 1;
  return reports
    .map((report) => {
      const label = computeLabel(report);
      if (label === undefined || !multi) return label;
      const stage = STAGE_NAMES.find(([prefix]) => report.component.startsWith(prefix))?.[1];
      return stage === undefined ? label : `${stage} ${label.replace(/^本次实际：/, '')}`;
    })
    .filter((label): label is string => label !== undefined)
    .join(' · ');
}

/**
 * 能否「选为生效」：只由文件层体检结论决定（report.ok，§10.1）——warn 级异常
 * （残留/无从对账/多余副本）不禁用生效，但必须上卡且自带修法；
 * fail、未校验、没装、未接入一律禁用。「待自检」可以生效：自检是就绪口径，不是准入闸。
 */
export function canActivate(model: ModelInfo, report: VerifyReport | undefined): boolean {
  if (!model.engine_ready || model.status !== 'installed') return false;
  return report?.ok === true;
}

/** 体检里所有 fail 项，供横幅一行说清「缺哪三件」。 */
export function failureNote(report: VerifyReport | undefined): string | undefined {
  if (report === undefined) return undefined;
  const failed = report.checks.filter((check) => check.status === 'fail');
  if (failed.length === 0) return undefined;
  return failed
    .map((check) => `${check.name}${check.detail === undefined ? '' : `：${check.detail}`}`)
    .join(' · ');
}

/** warn 项条数：不拦「选为生效」，但要上卡（§10.1 降级的另一半：可见 + 有修法）。 */
export function warnCount(report: VerifyReport | undefined): number {
  if (report === undefined) return 0;
  return report.checks.filter((check) => check.status === 'warn').length;
}

/** warn 项一行摘要：判据名 + 后端原话（行内截断展示，title 给全文）。 */
export function warnNote(report: VerifyReport | undefined): string | undefined {
  if (report === undefined) return undefined;
  const warns = report.checks.filter((check) => check.status === 'warn');
  if (warns.length === 0) return undefined;
  return warns
    .map((check) => `${check.name}${check.detail === undefined ? '' : `：${check.detail}`}`)
    .join(' · ');
}

/** warn 项短摘要（只列判据名与件数）：行内窄，详情在 title 与体检面板里。 */
export function warnSummary(report: VerifyReport | undefined): string | undefined {
  if (report === undefined) return undefined;
  const names = report.checks
    .filter((check) => check.status === 'warn')
    .map((check) => check.name);
  if (names.length === 0) return undefined;
  return `${String(names.length)} 项待修：${names.join('、')}`;
}

/** 分区只认后端下发的 engine_ready：体检结论改变不了「这台机器的工厂接没接它」。 */
export function partitionAssets(models: readonly ModelInfo[]): {
  usable: ModelInfo[];
  reserve: ModelInfo[];
} {
  return {
    usable: models.filter((model) => model.engine_ready),
    reserve: models.filter((model) => !model.engine_ready),
  };
}

export function formatBytes(bytes: number): string {
  if (bytes <= 0) return '—';
  const gb = bytes / 1024 ** 3;
  if (gb < 1) return `${String(Math.round(bytes / 1024 ** 2))}MB`;
  return `${gb.toFixed(2)}GB`;
}

/** 总览·模型资产：装了几件、占多少盘、几件待修、几件还是储备。 */
export interface AssetBytesByKind {
  readonly kind: string;
  readonly bytes: number;
}

export interface AssetSummary {
  readonly installed: number;
  readonly total: number;
  readonly bytes: number;
  readonly incomplete: number;
  readonly reserve: number;
  /** 已装模型按域聚合的落盘字节，顺序固定为语音/配音/视觉/配乐/文案。 */
  readonly bytesByKind: readonly AssetBytesByKind[];
}

/** 总览容量分布的域顺序；未列入的 kind 追加在后面，避免字节对不上总数。 */
const BYTE_KIND_ORDER = ['asr', 'tts', 'vision', 'music', 'llm'] as const;

export function assetSummary(models: readonly ModelInfo[], reports: Reports): AssetSummary {
  let installed = 0;
  let bytes = 0;
  let incomplete = 0;
  let reserve = 0;
  const bytesByKindMap: Record<string, number> = {};
  for (const model of models) {
    if (!model.engine_ready) reserve += 1;
    if (model.status === 'installed') {
      installed += 1;
      const size = model.size_bytes ?? 0;
      bytes += size;
      bytesByKindMap[model.kind] = (bytesByKindMap[model.kind] ?? 0) + size;
    }
    if (assetState(model, reportFor(reports, model.model_id)) === 'incomplete') incomplete += 1;
  }
  const orderedKinds = [
    ...BYTE_KIND_ORDER.filter((kind) => (bytesByKindMap[kind] ?? 0) > 0),
    ...Object.keys(bytesByKindMap).filter(
      (kind) =>
        !BYTE_KIND_ORDER.includes(kind as (typeof BYTE_KIND_ORDER)[number]) &&
        (bytesByKindMap[kind] ?? 0) > 0,
    ),
  ];
  const bytesByKind = orderedKinds.map((kind) => ({ kind, bytes: bytesByKindMap[kind] ?? 0 }));
  return { installed, total: models.length, bytes, incomplete, reserve, bytesByKind };
}

/** 总览·域卡概览：几件可用（引擎已接入）、几件待修（体检不通过）。 */
export interface DomainStats {
  readonly wired: number;
  readonly incomplete: number;
}

export function domainStats(
  models: readonly ModelInfo[],
  reports: Reports,
  kind: string,
): DomainStats {
  const domainModels = models.filter((model) => model.kind === kind);
  return {
    wired: domainModels.filter((model) => model.engine_ready).length,
    incomplete: domainModels.filter(
      (model) => assetState(model, reportFor(reports, model.model_id)) === 'incomplete',
    ).length,
  };
}

/** 生效卡的状态补充行：fail 给判据原文；待自检/未校验给能落地的下一步，不替业主下结论。 */
export function activeStateNote(
  state: AssetState,
  report: VerifyReport | undefined,
): string | undefined {
  const note = failureNote(report);
  if (note !== undefined) return note;
  if (state === 'untested') return '文件校验通过，但能力自检还没通过——资产行里点「自检」，过了才叫就绪';
  if (state === 'unsupported') return '该引擎没有能力层自检；文件体检通过后请用实际任务验证';
  if (state === 'unverified') return '还没校验过——资产行里点「体检」按判据核一遍';
  return undefined;
}

/**
 * 下载失败的原话（附录 B② + 规格 H3 §3.1.2）：由宿主行写进**可见文本**——
 * 一次性 toast 会自己消失，悬停要鼠标配合；只有分类不出原因的失败才允许只说「失败了」。
 */
export function downloadFailureNote(download: ModelDownloadState | undefined): string | undefined {
  if (download?.status !== 'failed') return undefined;
  return download.message === '' ? '上次下载失败了：服务端未给出分类原因' : `下载失败：${download.message}`;
}

/** 生效卡状态行的唯一出口：最近一次下载失败优先（比体检结论新），其次体检补充行。 */
export function cardStateNote(
  state: AssetState | null,
  report: VerifyReport | undefined,
  download: ModelDownloadState | undefined,
): string | undefined {
  const failed = downloadFailureNote(download);
  if (failed !== undefined) return failed;
  return state === null ? undefined : activeStateNote(state, report);
}

/** 「就绪与修复」段的一条待办：现象 + 后果（§10.5 三要素的前两件，动作在行内按钮上）。 */
export interface AttentionAsset {
  readonly model: ModelInfo;
  readonly report: VerifyReport | undefined;
  readonly selftest: SelftestResult | undefined;
  /** 现象：后端判据原文优先，状态类的给一句能回溯到判据的话。 */
  readonly note: string;
  /** 后果：影响什么——切过去会失败 / 没证实能用 / 只是占盘存疑。 */
  readonly consequence: string;
  readonly severity: 'fail' | 'unconfirmed' | 'warn';
  readonly tab: EngineTab;
}

/**
 * 待办清单（§10.2：每个异常态自带修法；行内动作由 RepairActions 按判据召唤）。
 * fail = 切过去会直接失败；unconfirmed = 没有证据能用（未校验/自检没过或没跑）；
 * warn = 能用但有事要做（残留占盘、无从对账、多余副本）。没落盘/储备档不进清单——
 * 前者走下载、后者本来就不能生效，就绪度格子里各有说法。
 */
export function attentionAssets(
  models: readonly ModelInfo[],
  reports: Reports,
  selftests?: SelftestResults,
): AttentionAsset[] {
  const items: AttentionAsset[] = [];
  for (const model of models) {
    if (!model.engine_ready || model.status !== 'installed') continue;
    const report = reportFor(reports, model.model_id);
    const selftest = selftests?.[model.model_id];
    const state = assetState(model, report, selftest);
    // 待办的「定位」必须落到资产自己的域；此前只分了 asr/tts，VL 资产会被带去配音页。
    const tab: EngineTab = TAB_OF_KIND[model.kind] ?? 'llm';
    const base = { model, report, selftest, tab };
    if (state === 'incomplete') {
      items.push({
        ...base,
        note: failureNote(report) ?? '体检未通过',
        consequence: '现在切过去会直接失败',
        severity: 'fail',
      });
    } else if (state === 'unverified') {
      items.push({
        ...base,
        note: '未校验：文件在，但还没按任何判据核过',
        consequence: '没有证据能用',
        severity: 'unconfirmed',
      });
    } else if (state === 'untested') {
      items.push({
        ...base,
        note:
          selftest === undefined
            ? '文件校验通过，但能力自检还没跑过'
            : `自检未通过：${selftest.error ?? '未知原因'}`,
        consequence: '文件在不等于能推——没证实能加载',
        severity: 'unconfirmed',
      });
    } else if (state === 'unsupported') {
      continue;
    } else {
      const note = warnNote(report);
      if (note !== undefined) {
        items.push({ ...base, note, consequence: '不影响推理，但占磁盘或存疑', severity: 'warn' });
      }
    }
  }
  const rank = { fail: 0, unconfirmed: 1, warn: 2 } as const;
  return [...items].sort((a, b) => rank[a.severity] - rank[b.severity]);
}

/**
 * 「选为生效」写回设置表的值——必须与 activeAsset 的查法严格互逆：
 * 本地 ASR 已统一为 audio.cpp MOSS，一项资产对应一个引擎名。
 */
export function activateSettings(model: ModelInfo): Record<string, string> {
  if (model.kind === 'asr') {
    // 候选是组合（转写 + 伴随模型）：引擎名只决定走哪条构建分支，生效必须由具体候选落账。
    return { 'asr.engine': model.engine, 'asr.model': model.model_id };
  }
  if (model.engine === 'audiocpp') {
    // 配音候选是同一引擎下的不同模型家族：引擎名只决定构建分支，生效落到具体候选。
    return { 'tts.engine': model.engine, 'tts.audiocpp_model': model.model_id };
  }
  return { 'tts.engine': model.engine };
}

/** 设置值 → 资产：既接受完整 model_id，也接受引擎名。 */
function findAsset(
  models: readonly ModelInfo[],
  kind: string,
  value: string,
): ModelInfo | undefined {
  if (value === '') return undefined;
  return models.find(
    (model) =>
      model.kind === kind &&
      (model.model_id === value || model.engine === value),
  );
}

/**
/** 域内**本地**模型：云端引擎（E-2 起 registry 如实标 cloud）不走本地资产库，
 * 它们的接入入口在「云端配置」域（engine_configs enable → 镜像生效设置键）。 */
export function localDomainModels(
  models: readonly ModelInfo[],
  kind: 'asr' | 'tts' | 'music',
): ModelInfo[] {
  return models.filter((model) => model.kind === kind && model.cloud !== true);
}

const AUDIOCPP_PRESET_MODEL = 'audiocpp-kokoro';
const AUDIOCPP_CLONE_MODELS = [
  'audiocpp-indextts2',
  'audiocpp-qwen3-tts',
  'audiocpp-cosyvoice3',
  'audiocpp-ming3-tts',
  'audiocpp-voxcpm2',
  'audiocpp-moss-tts-local',
  'audiocpp-fireredtts3',
];

function audiocppActiveAsset(
  models: readonly ModelInfo[],
  settings: Readonly<Record<string, string>>,
): ModelInfo | undefined {
  const candidates = models.filter((model) => model.kind === 'tts' && model.engine === 'audiocpp');
  if (candidates.length === 0) return undefined;
  const voice = (settings['tts.voice.audiocpp'] ?? '').trim();
  const usingRef = voice !== '' && (/[\\/]/.test(voice) || /\.(wav|mp3|flac|m4a|ogg)$/i.test(voice));
  const order = usingRef
    ? [...AUDIOCPP_CLONE_MODELS, AUDIOCPP_PRESET_MODEL]
    : [AUDIOCPP_PRESET_MODEL, ...AUDIOCPP_CLONE_MODELS];
  for (const modelId of order) {
    const hit = candidates.find((model) => model.model_id === modelId && model.status === 'installed');
    if (hit !== undefined) return hit;
  }
  for (const modelId of order) {
    const hit = candidates.find((model) => model.model_id === modelId);
    if (hit !== undefined) return hit;
  }
  return candidates[0];
}

export function activeAsset(
  models: readonly ModelInfo[],
  kind: 'asr' | 'tts',
  settings: Readonly<Record<string, string>>,
): ModelInfo | undefined {
  if (kind === 'tts') {
    const engine = settings['tts.engine'] ?? '';
    if (engine === 'audiocpp') {
      const modelId = settings['tts.audiocpp_model'] ?? '';
      const voice = (settings['tts.voice.audiocpp'] ?? '').trim();
      const usingRef = voice !== '' && (/[\\/]/.test(voice) || /\.(wav|mp3|flac|m4a|ogg)$/i.test(voice));
      const compatible = usingRef
        ? AUDIOCPP_CLONE_MODELS.includes(modelId)
        : modelId === AUDIOCPP_PRESET_MODEL;
      const chosen = models.find(
        (model) =>
          model.kind === 'tts' && model.engine === 'audiocpp' && model.model_id === modelId,
      );
      // 只有候选与音色类型兼容才按候选展示；例如选了克隆候选但仍用预置音色，
      // 实际合成走 Kokoro，生效卡也要如实显示 Kokoro。
      if (compatible && chosen !== undefined) return chosen;
      return audiocppActiveAsset(models, settings);
    }
    return findAsset(models, 'tts', engine);
  }
  const modelId = settings['asr.model'] ?? '';
  // 新键按候选 id 精确找回；老库里只有 asr.engine 时仍按引擎名兜底，避免升级后生效卡空掉。
  const picked = models.find((model) => model.kind === 'asr' && model.model_id === modelId);
  if (picked !== undefined) return picked;
  return findAsset(models, 'asr', settings['asr.engine'] ?? '');
}

/** 向导第 ④ 步交回的 model_id：库里查不到这一行就不给设置值，前端不猜。 */
export function activateById(
  models: readonly ModelInfo[],
  modelId: string,
): Record<string, string> | null {
  const picked = models.find((model) => model.model_id === modelId);
  return picked === undefined ? null : activateSettings(picked);
}

/**
 * 「外部资产」：登记本里认不出内置身份的那几条（model_id 为 null）。
 * 有 model_id 的登记不在这儿——它由内置清单的那一行自己带来源标记。
 */
export function externalAssets(records: readonly ImportRecord[], kind: string): ImportRecord[] {
  return records.filter((record) => record.model_id === null && record.kind === kind);
}

/** 按下「删除」到底会动到什么：只有真落进库的那一份才是删文件，仅登记的不碰业主的盘。 */
export function deleteNote(model: ModelInfo): string {
  const imported = model.imported;
  if (imported === undefined || imported === null) return '删除后可随时重新下载。';
  if (imported.mode === 'register') return '只撤销登记：你放在自己盘上的目录一个字节都不动。';
  return '本地导入的那一份：删除会清掉库里这一份文件，需要时用导入向导再落一次位。';
}
