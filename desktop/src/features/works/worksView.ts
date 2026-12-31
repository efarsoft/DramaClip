/** 成品库纯逻辑（09-10 §4.5 / 卷三图5）：分组、徽章三态文案、绝对时间、体积合计——不发 RPC。 */
import type { Episode, SelfCheck, WorkItem } from '@dramaclip/protocol';
import { MODE_INFO, baseModeOf, modeLabel } from '../../components/modeMeta';
import { tokens } from '../../styles/theme';

/** 模式色板（§3.4）：六枚全部从 tokens 派生，八种模式按序循环取用——色值只在 theme.ts 有一份。
 *  取色按 MODE_INFO 静态默认序而不是合并视图（0.2.9 A 批起排序可配）：模式色是身份
 *  属性，用户调卡片排序不该让同一模式的成片换颜色。变体卡（C 批）继承基础模式的色：
 *  它就是那个模式的另一种写法，不该在成品库里另领一色。 */
const MODE_COLORS = [
  tokens.colorPrimary,
  tokens.colorAccent,
  tokens.colorSuccess,
  tokens.colorWarning,
  tokens.colorError,
  tokens.colorInfo,
] as const;

export function modeColor(mode: string | undefined): string {
  if (mode === undefined) return tokens.textTertiary;
  const index = MODE_INFO.findIndex((item) => item.mode === baseModeOf(mode));
  return MODE_COLORS[index % MODE_COLORS.length] ?? tokens.colorPrimary;
}

export function durationLabel(s: number | undefined): string {
  if (s === undefined || s <= 0) return '';
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return `${String(m)}:${String(sec).padStart(2, '0')}`;
}

export function formatSize(bytes: number | undefined): string {
  if (bytes === undefined || bytes <= 0) return '—';
  return `${(bytes / 1048576).toFixed(1)} MB`;
}

/** 批量操作的量化确认（§3.4 规矩①）：合计体积一律 GB 两位小数，由实测字节换算。 */
export function formatTotalGb(bytes: number): string {
  return `${(bytes / 1073741824).toFixed(2)} GB`;
}
/** 完成时间：绝对 M/D HH:mm。不用「昨天/今天」——那是拿本机时钟冒充事实的相对话术。 */
export function formatWhen(ms: number | undefined): string {
  if (ms === undefined) return '';
  const date = new Date(ms);
  const hh = String(date.getHours()).padStart(2, '0');
  const mm = String(date.getMinutes()).padStart(2, '0');
  return `${String(date.getMonth() + 1)}/${String(date.getDate())} ${hh}:${mm}`;
}

/** 日期（完成/录入）：绝对 YYYY/MM/DD，只到日；缺失如实报「—」。与 formatWhen（M/D HH:mm）语义不同，不复用。 */
export function formatDate(ms: number | undefined): string {
  if (ms === undefined) return '—';
  const d = new Date(ms);
  return `${String(d.getFullYear())}/${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')}`;
}

export interface WorkGroup {
  readonly projectId: string;
  readonly name: string;
  readonly works: WorkItem[];
}

/** 回填窗口 72h（与 A/B 对照同口径）：出片满 72h 才催——数据没成熟不制造焦虑。 */
export const BACKFILL_WINDOW_MS = 72 * 60 * 60 * 1000;

export interface BackfillCoverage {
  /** 已回填发布数据的成片数（不设窗口——录了就计入）。 */
  readonly filled: number;
  /** 出片超 72h 未回填的成片，按完成时间正序（最旧的排最前）。 */
  readonly pending: WorkItem[];
}

/** 回填覆盖度（数据回流 W8 的运营半边）：底座已齐（录入区/对账/A-B），
 * 瓶颈是「发布后没有回来的理由」——这里把「该填没填」算成事实，横幅与
 * 对账抽屉共用同一份，不发 RPC。nowMs 由调用方注入（纯函数可测）。 */
export function backfillCoverage(works: readonly WorkItem[], nowMs: number): BackfillCoverage {
  const filled = works.filter((work) => work.publish_data != null).length;
  const pending = works
    .filter(
      (work) =>
        work.publish_data == null &&
        work.completed_at !== undefined &&
        nowMs - work.completed_at > BACKFILL_WINDOW_MS,
    )
    .sort((a, b) => (a.completed_at ?? 0) - (b.completed_at ?? 0));
  return { filled, pending };
}

/** 前端一次拉取的成片上限：剧 Tab / 状态计数 / 搜索排序都在本地做；
 *  超出该窗口的历史片暂不纳入，后续成片量上来后改服务端分页与聚合。 */
export const WORKS_FETCH_LIMIT = 500;

/** 按剧分组；剧内按完成时间倒序。剧间优先按项目创建时间倒序（新剧在前、老剧沉后），
 *  拿不到创建时间时回退该剧最新成片时间——旧调用不传 createdAtById 时行为不变。 */
export function groupWorks(
  works: readonly WorkItem[],
  createdAtById?: ReadonlyMap<string, number>,
): WorkGroup[] {
  const map = new Map<string, WorkGroup>();
  for (const work of works) {
    const group = map.get(work.project_id) ?? {
      projectId: work.project_id,
      name: work.project_name,
      works: [],
    };
    group.works.push(work);
    map.set(work.project_id, group);
  }
  const list = [...map.values()];
  for (const group of list) {
    group.works.sort((a, b) => (b.completed_at ?? 0) - (a.completed_at ?? 0));
  }
  return list.sort((a, b) => groupOrderOf(b, createdAtById) - groupOrderOf(a, createdAtById));
}

function latestOf(group: WorkGroup): number {
  return Math.max(...group.works.map((w) => w.completed_at ?? 0));
}

/** 剧间排序键：项目创建时间优先；缺创建时间（旧服务/测试）回退最新成片时间。 */
function groupOrderOf(group: WorkGroup, createdAtById?: ReadonlyMap<string, number>): number {
  return createdAtById?.get(group.projectId) ?? latestOf(group);
}

/** 单条成片的筛选状态：与后端 exports 仓储同口径——selfcheck_state 三值等值匹配，
 *  汇总列为 NULL（从未自检）归 unchecked。前端不再自行从四项徽章反推（服务端是权威）。 */
export function workStateKey(work: WorkItem): WorksFilterKey {
  const state = work.selfcheck_state;
  if (state === 'passed' || state === 'failed' || state === 'partial') return state;
  return 'unchecked';
}

export interface WorkStateCounts {
  all: number;
  passed: number;
  failed: number;
  partial: number;
  unchecked: number;
}

/** 各状态计数（顶部 chips）；调用方先按当前剧范围过滤，计数即该剧口径。 */
export function countByState(works: readonly WorkItem[]): WorkStateCounts {
  const counts: WorkStateCounts = {
    all: works.length,
    passed: 0,
    failed: 0,
    partial: 0,
    unchecked: 0,
  };
  for (const work of works) {
    counts[workStateKey(work)] += 1;
  }
  return counts;
}

export type WorksSortKey = 'recent' | 'duration' | 'size';

/** 搜索：角度名 / 剧名 / 模式（原始 id 与中文名）/ 取材集，空格分隔的任一片段都命中即可。 */
export function searchWorks(works: readonly WorkItem[], query: string): WorkItem[] {
  const terms = query.trim().toLowerCase().split(/\s+/).filter((term) => term !== '');
  if (terms.length === 0) return [...works];
  return works.filter((work) => {
    const haystack = [
      work.angle,
      work.project_name,
      work.narration_mode,
      modeLabel(work.narration_mode),
      episodeLabel(work.episode_ids),
    ]
      .filter((part): part is string => Boolean(part))
      .join(' ')
      .toLowerCase();
    return terms.every((term) => haystack.includes(term));
  });
}

/** 排序：最近完成（默认，缺时间沉底）/ 时长 / 体积；不改原数组。 */
export function sortWorks(works: readonly WorkItem[], sort: WorksSortKey): WorkItem[] {
  const list = [...works];
  if (sort === 'duration') {
    list.sort((a, b) => (b.duration_s ?? 0) - (a.duration_s ?? 0));
  } else if (sort === 'size') {
    list.sort((a, b) => (b.size_bytes ?? 0) - (a.size_bytes ?? 0));
  } else {
    list.sort((a, b) => (b.completed_at ?? 0) - (a.completed_at ?? 0));
  }
  return list;
}

/** 剧 Tab 聚合：只含有成片的剧；createdAt 取项目创建时间，缺失回退最新成片时间。 */
export interface WorkDramaTab {
  readonly projectId: string;
  readonly name: string;
  readonly count: number;
  /** 有红片数（Tab 红胶囊）。 */
  readonly failed: number;
  /** 有灰/未检数（Tab 黄胶囊，仅在无红时显示）。 */
  readonly gray: number;
  readonly createdAt: number;
}

interface DramaTabAccum {
  projectId: string;
  name: string;
  count: number;
  failed: number;
  gray: number;
  latest: number;
}

export function dramaTabs(
  works: readonly WorkItem[],
  createdAtById?: ReadonlyMap<string, number>,
): WorkDramaTab[] {
  const map = new Map<string, DramaTabAccum>();
  for (const work of works) {
    const tab =
      map.get(work.project_id) ??
      { projectId: work.project_id, name: work.project_name, count: 0, failed: 0, gray: 0, latest: 0 };
    tab.count += 1;
    const key = workStateKey(work);
    if (key === 'failed') tab.failed += 1;
    if (key === 'partial' || key === 'unchecked') tab.gray += 1;
    tab.latest = Math.max(tab.latest, work.completed_at ?? 0);
    map.set(work.project_id, tab);
  }
  return [...map.values()]
    .map((tab) => ({
      projectId: tab.projectId,
      name: tab.name,
      count: tab.count,
      failed: tab.failed,
      gray: tab.gray,
      createdAt: createdAtById?.get(tab.projectId) ?? tab.latest,
    }))
    .sort((a, b) => b.createdAt - a.createdAt);
}

export type PublishCellState = 'filled' | 'due' | 'fresh';

/** 发布列：已回填 / 超 72h 待回填（催）/ 尚未到窗口。nowMs 注入便于测试。 */
export function publishCellState(work: WorkItem, nowMs: number): PublishCellState {
  if (work.publish_data != null) return 'filled';
  if (work.completed_at !== undefined && nowMs - work.completed_at > BACKFILL_WINDOW_MS) return 'due';
  return 'fresh';
}

export type QcTone = 'ok' | 'fail' | 'warn' | 'none';

export interface QcSummary {
  readonly tone: QcTone;
  /** 列表汇总胶囊短文案；度量原文在详情抽屉里。 */
  readonly label: string;
}

/** 正常自检收敛为一枚胶囊：红片露出第一项异常，灰片报未量项数，其余不占视觉。 */
export function qcSummary(work: WorkItem): QcSummary {
  const key = workStateKey(work);
  const badges = selfCheckBadges(work.selfcheck);
  if (key === 'failed') {
    const firstFail = badges.find((badge) => badge.tone === 'fail');
    return { tone: 'fail', label: firstFail ? stripBadgeMark(firstFail.text) : '有异常' };
  }
  if (key === 'partial') {
    const missing = badges.filter((badge) => badge.tone === 'none').length;
    return {
      tone: 'warn',
      label: missing > 0 ? `${String(missing)} 项未量到` : '部分指标未过',
    };
  }
  if (key === 'passed') return { tone: 'ok', label: '自检通过' };
  return { tone: 'none', label: '未自检' };
}

function stripBadgeMark(text: string): string {
  return text.replace(/^[✓✕—]\s*/u, '');
}

export interface AngleLabel {
  /** 可放进金色 Tag 的短前缀（如「角度一」）；拆不出来就不显示 Tag。 */
  readonly tag?: string;
  /** 主标题：分隔符后的具体角度名；无角度时回退调用方给的模式名。 */
  readonly title: string;
}

/** 把「角度一 · 替身真相」拆成金 Tag 短前缀 + 标题，避免 Tag 与标题把整串各渲染一遍。
 *  前缀过长（不是序号/短标签）或没有后半段时不硬拆，整串作为标题。 */
export function splitAngle(
  angle: string | null | undefined,
  fallbackTitle: string,
): AngleLabel {
  const raw = angle?.trim();
  if (raw === undefined || raw === '') return { title: fallbackTitle };
  const parts = raw.split(/[·・|]/u).map((part) => part.trim());
  if (parts.length >= 2) {
    const head = parts[0] ?? '';
    const rest = parts.slice(1).join(' · ').trim();
    if (head !== '' && rest !== '' && head.length <= 8) return { tag: head, title: rest };
  }
  return { title: raw };
}

/** 卡面取材行：有集数映射给区间（EP04–EP11），没有就只报条数——拿不到的不编。 */
export function episodeLabel(
  episodeIds: readonly string[] | null | undefined,
  episodes?: readonly Episode[],
): string {
  if (episodeIds === null || episodeIds === undefined || episodeIds.length === 0) return '';
  if (episodes !== undefined) {
    const numbers = episodeIds
      .map((id) => episodes.find((ep) => ep.id === id)?.episode_number)
      .filter((n): n is number => n !== undefined);
    if (numbers.length === episodeIds.length) {
      const min = Math.min(...numbers);
      const max = Math.max(...numbers);
      const one = `EP${String(min).padStart(2, '0')}`;
      return min === max ? `取材 ${one}` : `取材 ${one}–EP${String(max).padStart(2, '0')}`;
    }
  }
  return `取材 ${String(episodeIds.length)} 集`;
}

/** 自检筛选 chip（#30）：'all' 只活在界面层，不发服务端。 */
export type WorksFilterKey = 'all' | 'passed' | 'failed' | 'partial' | 'unchecked';

export const WORKS_FILTERS: readonly { key: WorksFilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'passed', label: '自检通过' },
  { key: 'failed', label: '有红' },
  // partial = 「有灰无红」（自检部分量到、部分量不到）：此前筛不出也看不见（规格 §1.4）
  { key: 'partial', label: '有灰' },
  { key: 'unchecked', label: '未检' },
];

/** 徽章三态（意见08）：✓ 实底绿 / ✕ 红带度量原文 / — 灰描边空心。「—」与绿勾是两种视觉。 */
export interface SelfCheckBadge {
  readonly key: string;
  readonly tone: 'ok' | 'fail' | 'none';
  readonly text: string;
  /** 度量原文（tooltip 与详情页「看度量原文」）；未检时说明量不到的原因。 */
  readonly detail: string;
}

export function selfCheckBadges(sc: SelfCheck | null | undefined): SelfCheckBadge[] {
  if (sc === null || sc === undefined) {
    return [
      { key: 'duration', tone: 'none', text: '— 时长未检', detail: '从未自检' },
      { key: 'narration', tone: 'none', text: '— 配音未检', detail: '从未自检' },
      { key: 'silence', tone: 'none', text: '— 静音段未检', detail: '从未自检' },
      { key: 'freeze', tone: 'none', text: '— 冻结帧未检', detail: '从未自检' },
    ];
  }
  return [durationBadge(sc), narrationBadge(sc), silenceBadge(sc), freezeBadge(sc)];
}

function tone(pass: boolean | null): 'ok' | 'fail' | 'none' {
  if (pass === true) return 'ok';
  if (pass === false) return 'fail';
  return 'none';
}

function durationBadge(sc: SelfCheck): SelfCheckBadge {
  const item = sc.duration;
  const detail =
    item.measured_s !== undefined && item.budget_s !== undefined
      ? `实测 ${item.measured_s.toFixed(1)}s · 声明 ${item.budget_s.toFixed(1)}s · 容差 ${item.tolerance_s?.toFixed(1) ?? '?'}s`
      : '声明或实测时长拿不到';
  return {
    key: 'duration',
    tone: tone(item.pass),
    text: item.pass === true ? '✓ 时长达标' : item.pass === false ? '✕ 时长不达标' : '— 时长未检',
    detail,
  };
}

function narrationBadge(sc: SelfCheck): SelfCheckBadge {
  const item = sc.narration;
  const audio = item.has_audio === true ? '有音轨' : '无音轨';
  const detail =
    item.expected === 'none'
      ? item.has_audio === true
        ? '原声模式，有音轨即过'
        : '无音轨'
      : item.planned_segments !== undefined
        ? `方案旁白段 ${String(item.planned_segments)} 条 · ${audio}`
        : '方案缺失，配音判据量不到';
  return {
    key: 'narration',
    tone: tone(item.pass),
    text: item.pass === true ? '✓ 含配音' : item.pass === false ? '✕ 配音不足' : '— 配音未检',
    detail,
  };
}

function silenceBadge(sc: SelfCheck): SelfCheckBadge {
  const item = sc.silence;
  const detail =
    item.reason ??
    (item.mean_volume_db !== undefined
      ? `整片均值 ${item.mean_volume_db.toFixed(1)} dB · 下限 -70 dB`
      : '响度量不到');
  return {
    key: 'silence',
    tone: tone(item.pass),
    text: item.pass === true ? '✓ 无静音段' : item.pass === false ? '✕ 有静音段' : '— 静音段未检',
    detail,
  };
}

function freezeBadge(sc: SelfCheck): SelfCheckBadge {
  const item = sc.freeze;
  const detail =
    item.max_freeze_s !== undefined
      ? `最长静止段 ${item.max_freeze_s.toFixed(1)}s · 上限 2.0s`
      : '画面量不到';
  return {
    key: 'freeze',
    tone: tone(item.pass),
    text:
      item.pass === true ? '✓ 无长冻结帧' : item.pass === false ? '✕ 有长冻结帧' : '— 冻结帧未检',
    detail,
  };
}

/** 四项徽章之外的读数行（成片详情）。这些项不进汇总态，**有数才出行**——早期成绩单
 *  没有这些键就不编造行。它们早在服务端落库（开场质检 / 收尾出点 / 音画同步 /
 *  响度读数 / 画面落位 / 残字影子），此前协议类型里没有、界面一行都没显示过
 *  （2026-11-24 审查实锤）。 */
export interface SelfCheckReading {
  readonly key:
    'opening' | 'ending' | 'avsync' | 'caption_placement' | 'loudness' | 'caption_residue';
  readonly tone: SelfCheckBadge['tone'];
  readonly text: string;
  readonly detail: string;
}

function openingReading(sc: SelfCheck): SelfCheckReading | null {
  const opening = sc.opening;
  if (opening === undefined || opening === null) return null;
  return {
    key: 'opening',
    tone: tone(opening.pass),
    text:
      opening.pass === true
        ? '✓ 开场有可闻声'
        : opening.pass === false
          ? '✕ 开场静默'
          : '— 开场未检',
    detail:
      opening.reason ??
      (opening.window_s !== undefined && opening.mean_volume_db !== undefined
        ? `前 ${opening.window_s.toFixed(0)}s 均值 ${opening.mean_volume_db.toFixed(1)} dB`
        : '量不到'),
  };
}

function endingReading(sc: SelfCheck): SelfCheckReading | null {
  const ending = sc.ending;
  if (ending === undefined) return null;
  const cut = ending.end_s !== undefined ? `最后一刀在 ${ending.end_s.toFixed(1)}s` : '最后一刀';
  return {
    key: 'ending',
    tone: tone(ending.pass),
    text:
      ending.pass === true
        ? '✓ 收尾切在句末'
        : ending.pass === false
          ? '✕ 收尾把话切断'
          : '— 收尾未检',
    detail:
      ending.reason === 'mid_line'
        ? `${cut}，落在台词「${ending.line ?? ''}」中间——话被拦腰`
        : ending.reason === 'mid_sentence'
          ? `${cut}，上一句还不是句末、下一句紧接着就来——答案没录进来`
          : ending.pass === true
            ? '出点落在句末'
            : '没有台词时间轴，量不到',
  };
}

function avsyncReading(sc: SelfCheck): SelfCheckReading | null {
  const avsync = sc.avsync;
  if (avsync === undefined) return null;
  const measured = avsync.median_ms !== undefined && avsync.dispersion_ms !== undefined;
  const advisory = avsync.advisory === true;
  const failed = avsync.pass === false;
  const criterion = advisory
    ? '旧严格判据 ≤ 40 ms，当前仅观察、不拦截自动交付'
    : '判据均 ≤ 40 ms';
  return {
    key: 'avsync',
    tone: advisory && failed ? 'none' : tone(avsync.pass),
    text:
      avsync.pass === true
        ? '✓ 音画同步'
        : failed
          ? advisory
            ? '· 音画同步观察'
            : '✕ 音画偏移'
          : measured && advisory
            ? '· 音画同步观察'
            : '— 音画同步未检',
    detail: measured
      ? `各采样点偏移中位 ${avsync.median_ms.toFixed(1)} ms · 离散 ${avsync.dispersion_ms.toFixed(
          1,
        )} ms · ${String(avsync.samples ?? '?')} 点 · ${criterion}` +
        (avsync.intercept_ms !== undefined && avsync.slope_ms_per_min !== undefined
          ? ` · 常数延迟 ${avsync.intercept_ms.toFixed(1)} ms · 漂移 ${avsync.slope_ms_per_min.toFixed(
              1,
            )} ms/分`
          : '')
      : '有效采样点不足两点，量不到',
  };
}

function captionPlacementReading(sc: SelfCheck): SelfCheckReading | null {
  const placement = sc.caption_placement;
  if (placement === undefined) return null;
  const measured =
    placement.measured_top !== undefined &&
    placement.measured_bottom !== undefined &&
    placement.expected_top !== undefined &&
    placement.expected_bottom !== undefined;
  return {
    key: 'caption_placement',
    tone: tone(placement.pass),
    text:
      placement.pass === true
        ? '✓ 字幕盖住台词带'
        : placement.pass === false
          ? '✕ 字幕偏离台词带'
          : '— 字幕落位未检',
    detail: measured
      ? `字幕实测 ${placement.measured_top.toFixed(2)}–${placement.measured_bottom.toFixed(2)} · 台词带 ${placement.expected_top.toFixed(2)}–${placement.expected_bottom.toFixed(2)}（画面高占比）· 中心偏 ${placement.center_offset?.toFixed(2) ?? '?'}`
      : (placement.reason ?? '量不到'),
  };
}

function loudnessReading(sc: SelfCheck): SelfCheckReading | null {
  const loudness = sc.loudness;
  if (loudness === undefined || loudness === null) return null;
  // 读数不设徽章：导出链的复核门禁已经硬失败守门，这里只是归一后的复核实测（历史账）。
  // v5 起带 pass（阈值随回执来，前端不重算）：判定写进同一行文字，不新增颜色档。
  const judged =
    loudness.pass === true
      ? `在 ±${(loudness.limit_lu ?? 0.5).toFixed(1)} LU 内`
      : loudness.pass === false
        ? `超出 ±${(loudness.limit_lu ?? 0.5).toFixed(1)} LU`
        : '未判定';
  return {
    key: 'loudness',
    tone: 'none',
    text: '响度读数',
    detail: `综合响度 ${loudness.measured_i.toFixed(1)} LUFS（目标 ${loudness.target_i.toFixed(
      1,
    )}，偏 ${loudness.deviation_lu.toFixed(1)} LU，${judged}）· 真峰值 ${loudness.measured_tp.toFixed(
      1,
    )} dBTP（上限 ${loudness.target_tp.toFixed(1)}）· 响度范围 ${loudness.lra.toFixed(1)} LU`,
  };
}

function captionResidueReading(sc: SelfCheck): SelfCheckReading | null {
  const residue = sc.caption_residue;
  if (residue === undefined || (residue.band_frames ?? 0) <= 0) return null;
  // 影子项：只攒数据不改徽章
  return {
    key: 'caption_residue',
    tone: 'none',
    text: '残字候选',
    detail: `字幕带内多出一簇文字的帧 ${String(residue.residue_frames ?? 0)}/${String(
      residue.band_frames ?? 0,
    )}（攒数据用，不作判定）`,
  };
}

export function selfCheckReadings(sc: SelfCheck | null | undefined): SelfCheckReading[] {
  if (sc === null || sc === undefined) {
    return [];
  }
  return [
    openingReading(sc),
    endingReading(sc),
    avsyncReading(sc),
    captionPlacementReading(sc),
    loudnessReading(sc),
    captionResidueReading(sc),
  ].filter((row): row is SelfCheckReading => row !== null);
}

/** 已选成片的合计字节（量化确认的数据源）。 */
export function selectedBytes(works: readonly WorkItem[]): number {
  return works.reduce((sum, work) => sum + (work.size_bytes ?? 0), 0);
}
