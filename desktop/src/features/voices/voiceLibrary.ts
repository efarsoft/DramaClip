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

/** 形态：直用=引擎自带音色（不出模型）、克隆=用参考音复刻、云端=供应商音色名。 */
const KIND_LABEL: Record<string, string> = {
  reference: '克隆',
  'preset.local': '直用',
  'preset.cloud': '直用·云端',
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
  return ENGINE_LABEL[engine] ?? (engine === '' ? '未选引擎' : engine);
}

/** 「直用」/「克隆」：一句话说清这张卡会不会随模型走、会不会变声。 */
export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind;
}

/** 「内置 · 直用 · 本地 · 5.0s」；时长取不到就省掉它，不写 0.0s。 */
export function metaLine(profile: VoiceProfileView): string {
  const seconds = durationOf(profile);
  const parts = [sourceLabel(profile), kindLabel(profile.kind), engineLabel(profile.engine)];
  if (seconds !== null) parts.push(`${seconds.toFixed(1)}s`);
  return parts.join(' · ');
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
  return engine === '' || profile.engine === engine;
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
