/** 音色卡的显示口径（0.2.8 A-M2）：徽章、来源、时长、能不能「设为旁白」。
 *
 *  服务端已经把 usable / referenced_by 算好了——这里**不重算可用性**，只把
 *  「不能用的原因」翻译成人话。规则写在一处，卡、项目选择、空态都调它。
 */
import type { VoiceProfileView } from '@dramaclip/protocol';

export type VoiceTone = 'success' | 'info' | 'warning' | 'error';

export interface VoiceBadge {
  label: string;
  tone: VoiceTone;
  /** 徽章背后的事实：悬停/详情显示，不让「不可用」三个字悬空。 */
  why: string;
}

const SOURCE_LABEL: Record<string, string> = {
  builtin: '内置',
  auto: '本剧提取',
  upload: '导入',
  cloud_seed: '云端预设',
  designed: '设计音色',
};

/** 发声方式：可克隆=参考音复刻；固定=模型自带音色名；云端=供应商音色名。 */
const KIND_LABEL: Record<string, string> = {
  reference: '可克隆',
  'preset.local': '固定音色',
  'preset.cloud': '固定音色·云端',
  designed: '设计',
  cloud_live: '云端',
};

const ENGINE_LABEL: Record<string, string> = {
  // 音色卡上的引擎名只表达「本地配音」这一来源；底层运行时是实现细节，不进界面。
  audiocpp: '本地配音',
  edge: 'Edge',
  dashscope: '百炼',
  cosyvoice_cloud: '百炼',
  openai_compat: '兼容端点',
};

/**
 * 旧引擎/模型家族名 → 当前工厂引擎（与后端 factory._ENGINE_ALIASES 同一份口径）。
 * kokoro/indextts2 是本地配音运行时内部的模型家族，不是独立引擎；旧音色卡的
 * `engine` 字段仍可能写着这些名字，展示与分组前先归一，避免把它们误判成云端。
 */
const ENGINE_ALIASES: Record<string, string> = {
  kokoro: 'audiocpp',
  kokoro_tts: 'audiocpp',
  indextts2: 'audiocpp',
  index_tts2: 'audiocpp',
  qwen3tts: 'audiocpp',
  qwen3_tts: 'audiocpp',
  cosyvoice3: 'audiocpp',
  dashscope: 'cosyvoice_cloud',
};

const CLOUD_ENGINES = new Set(['edge', 'cosyvoice_cloud', 'openai_compat']);

export function canonicalEngine(engine: string): string {
  const name = engine.trim();
  return ENGINE_ALIASES[name] ?? name;
}

export type VoiceGroupKey = 'local' | 'clone' | 'cloud';

export const VOICE_GROUP_LABELS: Record<VoiceGroupKey, string> = {
  local: '模型固定音色（Kokoro 82M）',
  clone: '参考音色（可克隆）',
  cloud: '云端音色',
};

/** 组标题右侧那句解释：分组已经表达了发声方式，就不在每行重复同一串词。 */
export const VOICE_GROUP_TIPS: Record<VoiceGroupKey, string> = {
  local: '由 Kokoro 82M 模型固定提供，不支持克隆；本地内置需要先下载 Kokoro 模型',
  clone: '用参考音复刻，不绑定具体克隆模型；需已安装克隆模型',
  cloud: '由在线服务提供，音色可能随供应商调整',
};

/** 本地固定音色当前只来自 Kokoro 家族（与后端 KOKORO_FAMILY 同口径）。 */
const AUDIOCPP_FIXED_MODEL_NAME = 'Kokoro 82M';
const AUDIOCPP_FIXED_MODEL_FAMILY = 'kokoro_tts';

/** 模型固定音色所属的模型名：本地 audio.cpp 预置音色固定为 Kokoro 82M；其他引擎返回空串。 */
export function fixedModelLabel(profile: VoiceProfileView): string {
  if (voiceGroup(profile) !== 'local') return '';
  return canonicalEngine(profile.engine) === 'audiocpp' ? AUDIOCPP_FIXED_MODEL_NAME : '';
}

/** 详情/技术信息里的发声模型：模型名 + 家族标识；云端音色仍回落到供应商名。 */
export function modelSourceLabel(profile: VoiceProfileView): string {
  const fixed = fixedModelLabel(profile);
  if (fixed !== '') return `${fixed}（${AUDIOCPP_FIXED_MODEL_FAMILY}）`;
  return engineLabel(profile.engine);
}

export type VoiceCapability = 'clone' | 'fixed' | 'cloud';

/** 这张卡的发声方式。 */
export function capabilityOf(profile: VoiceProfileView): VoiceCapability {
  if (profile.kind === 'reference') return 'clone';
  return voiceGroup(profile) === 'cloud' ? 'cloud' : 'fixed';
}

/** 跟随全局时的「当前声音」展示：能对上音色库里的卡就用卡名与能力标签；
 *  对不上但像 Kokoro 预置 ID（zf_/zm_）时也不把内部 ID 赤裸展示。 */
export function effectiveVoiceLabel(
  effectiveVoice: string,
  items: readonly VoiceProfileView[] | null,
): string {
  const raw = effectiveVoice.trim();
  if (raw === '') return '未设置（出片时会提示）';
  const hit = (items ?? []).find(
    (profile) => profile.archived_at === null && (profile.payload === raw || profile.name === raw),
  );
  if (hit !== undefined) return `${hit.name} · ${capabilityLabel(hit)}`;
  if (/^(zf_|zm_)/.test(raw)) return `${AUDIOCPP_FIXED_MODEL_NAME} 固定音色（${raw}）`;
  return raw;
}

export function capabilityLabel(profile: VoiceProfileView): string {
  const capability = capabilityOf(profile);
  if (capability === 'clone') return '参考音色（可克隆）';
  if (capability === 'cloud') return '云端音色';
  const model = fixedModelLabel(profile);
  return model === ''
    ? '模型固定音色（不支持克隆）'
    : `模型固定音色（${model}，不支持克隆）`;
}

/**
 * 资源库分组：克隆（导入/本剧提取的参考音）优先；本地运行时自带的预设归「本地」；
 * 供应商在线音色归「云端」。旧 kokoro 预设可能被回填逻辑误标成 preset.cloud，
 * 这里按归一后的引擎纠正——本地引擎的预设不是会下线的云端音色。
 */
export function voiceGroup(profile: VoiceProfileView): VoiceGroupKey {
  if (profile.kind === 'reference') return 'clone';
  const engine = canonicalEngine(profile.engine);
  if (engine === 'audiocpp') return 'local';
  if (
    CLOUD_ENGINES.has(engine) ||
    profile.kind === 'preset.cloud' ||
    profile.kind === 'cloud_live'
  ) {
    return 'cloud';
  }
  return 'local';
}

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function durationOf(profile: VoiceProfileView): number | null {
  return num(profile.qc.duration_s);
}

export function gradeOf(profile: VoiceProfileView): string {
  const grade = profile.qc.grade;
  return typeof grade === 'string' ? grade : '';
}

export function qcReason(profile: VoiceProfileView): string {
  const reason = profile.qc.reason;
  return typeof reason === 'string' ? reason : '';
}

export function sourceLabel(profile: VoiceProfileView): string {
  return SOURCE_LABEL[profile.source] ?? profile.source;
}

export function engineLabel(engine: string): string {
  const canonical = canonicalEngine(engine);
  return ENGINE_LABEL[canonical] ?? (canonical === '' ? '未选引擎' : canonical);
}

/** 括号内整段都在讲运行时/格式时，把这个注记括号拿掉（许可、用途括号不含运行时名，不匹配）。 */
const TECH_PAREN_PATTERN =
  /\s*[（(][^（）()]*?(?:audio\.cpp|audiocpp|llama\.cpp)[^（）()]*?[）)]/gi;
const LICENSE_HINT_PATTERN = /apache|\bmit\b|\bgpl\b|\bbsd\b|license|许可/i;
const SEPARATOR_PATTERN = /\s*[·•|]\s*(?:[·•|]\s*)+/g;
const EDGE_SEPARATOR_PATTERN = /^[\s·•|]+|[\s·•|]+$/g;

/**
 * 音色来源行（后端 origin_note 快照）的展示清洗：用户无需知道底层运行时与模型格式。
 * 纯技术括号（如「(audio.cpp GGUF)」）整段移除；若括号里还带着许可信息则只替换名称、
 * 保留许可；裸出现的运行时名换成产品化说法。模型专名里的 GGUF（如 Kokoro-82M-GGUF）
 * 不是独立运行时注记，保持不动。只作用于展示，不改写已落库的来源文本。
 */
export function humanizeSourceNote(note: string): string {
  if (typeof note !== 'string' || note.trim() === '') return '';
  let text = note.replace(TECH_PAREN_PATTERN, (match) =>
    LICENSE_HINT_PATTERN.test(match) ? match : '',
  );
  text = text
    .replace(/audio\.cpp|audiocpp/gi, '本地语音引擎')
    .replace(/llama\.cpp/gi, '本地推理引擎');
  text = text
    .replace(SEPARATOR_PATTERN, ' · ')
    .replace(EDGE_SEPARATOR_PATTERN, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
  return text;
}

/** 「直用」/「克隆」：一句话说清这张卡会不会随模型走、会不会变声。 */
export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind;
}

/**
 * 名称下方的一句话副标题：只讲这把嗓子的形态 / 质检状态；来源与样本时长
 * 交给列表右侧的「来源列」，避免同一行把「本剧提取 · 克隆 · 本地 · 时长」重复堆四遍。
 */
export function descLine(profile: VoiceProfileView): string {
  const group = voiceGroup(profile);
  if (group === 'cloud') return `云端音色 · ${engineLabel(profile.engine)}`;
  if (group === 'local') {
    const model = fixedModelLabel(profile);
    return model === '' ? '模型固定音色 · 不支持克隆' : `${model} 固定音色 · 不支持克隆`;
  }
  if (profile.archived_at !== null) return '参考音色 · 可克隆';
  if (!profile.usable) return '参考音色待整理 · 可克隆';
  return gradeOf(profile) === 'good' ? '干净参考音 · 可克隆' : '参考音色 · 可克隆';
}

export interface SourceLines {
  /** 来源列第一行（较亮）：归属。 */
  primary: string;
  /** 来源列第二行（较弱）：样本时长或云端代价提示。 */
  secondary: string;
}

/**
 * 列表右侧的双行来源：本地=模型自带/样本时长；克隆=来路/样本时长；
 * 云端=供应商预设/在线代价。剧名与原始文件名服务端未登记时不编造。
 */
export function sourceLines(profile: VoiceProfileView): SourceLines {
  const seconds = durationOf(profile);
  const sample = seconds === null ? '参考音频' : `样本 ${seconds.toFixed(1)}s`;
  const group = voiceGroup(profile);
  if (group === 'cloud') {
    return {
      primary: `云端固定音色 · ${engineLabel(profile.engine)}`,
      secondary: profile.volatile ? '供应商可能调整或下架' : '需在引擎中心配置服务',
    };
  }
  if (group === 'local') {
    const model = fixedModelLabel(profile);
    return {
      primary: model === '' ? '模型固定 · 不参与克隆' : `${model} 模型固定 · 不参与克隆`,
      secondary: seconds === null ? '随模型安装' : `样本 ${seconds.toFixed(1)}s`,
    };
  }
  return { primary: `${sourceLabel(profile)} · 可克隆`, secondary: sample };
}

/**
 * 波形装饰条的确定性高度（8–27px）。真实峰值没有随音色登记，这里只做**纯装饰**：
 * 用音色 id 做种子，同一行每次渲染形状稳定，不随刷新跳动，也不冒充音频分析结果。
 */
export function waveBars(seed: string, count = 16): number[] {
  let hash = 1;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  let state = hash || 1;
  const bars: number[] = [];
  for (let i = 0; i < count; i += 1) {
    // xorshift32：轻量确定性伪随机，足够生成不重复的高低轮廓。
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    state >>>= 0;
    bars.push(8 + (state % 20));
  }
  return bars;
}

export function badgeOf(profile: VoiceProfileView): VoiceBadge {
  if (profile.archived_at !== null) {
    return {
      label: '已归档',
      tone: 'error',
      why: '归档的卡不能再绑到项目；已经绑着的项目下次出片会提示「音色已归档」',
    };
  }
  if (!profile.usable) {
    const reason = qcReason(profile) || '参考音质检没用过';
    return gradeOf(profile) === 'poor'
      ? { label: '不可用', tone: 'error', why: reason }
      : { label: '需清洗', tone: 'warning', why: reason };
  }
  if (profile.volatile) {
    return {
      label: '云端·可能失效',
      tone: 'info',
      why: '音色由供应商提供：下架或换机器都会变声，成片前重新试听一遍',
    };
  }
  return { label: '可用', tone: 'success', why: '' };
}

/** 卡名默认取文件名（去掉扩展名）：让人一眼认出「这段是我从哪儿弄来的」。 */
export function nameFromPath(path: string): string {
  const base = path.split(/[\\/]/).pop() ?? path;
  const dot = base.lastIndexOf('.');
  return dot > 0 ? base.slice(0, dot) : base;
}

/** 这张卡是不是属于当前生效引擎——不属于也能用（解析链允许显式点名），但要提示代价。 */
export function suitsEngine(profile: VoiceProfileView, engine: string): boolean {
  if (engine === '') return true;
  return canonicalEngine(profile.engine) === canonicalEngine(engine);
}

/** 与具体剧集无关的「这张卡本身能不能设」：归档/质检/引擎形态。缺项目是可选剧解决的导航问题，不算卡禁用。 */
export function profileUnavailableReason(
  profile: VoiceProfileView,
  engine: string,
): string {
  if (profile.archived_at !== null) return '这张卡已归档';
  if (!profile.usable) return qcReason(profile) || '参考音质检没过';
  if (!suitsEngine(profile, engine)) {
    return `这张卡属于 ${engineLabel(profile.engine)}：设为旁白会把配音引擎一起切过去`;
  }
  return '';
}

/** 「设为旁白」不给点的原因；空串=可点。项目没打开时是「没项目可绑」，不是卡的问题。 */
export function setVoiceBlocked(
  profile: VoiceProfileView,
  ctx: { engine: string; projectId: string | null },
): string {
  if (profile.archived_at !== null) return '这张卡已归档';
  if (!profile.usable) return qcReason(profile) || '参考音质检没过';
  if (ctx.projectId === null) return '先在剧库打开一部剧，再设旁白';
  if (!suitsEngine(profile, ctx.engine)) {
    return `这张卡属于 ${engineLabel(profile.engine)}：设为旁白会把配音引擎一起切过去`;
  }
  return '';
}

/** 列表排序：能用的在前，其次按新建时间倒序——手滑归档的卡不该占第一屏。 */
export function sortCards(list: readonly VoiceProfileView[]): VoiceProfileView[] {
  return [...list].sort((left, right) => {
    const usable = Number(right.usable) - Number(left.usable);
    if (usable !== 0) return usable;
    return right.created_at - left.created_at;
  });
}
