/** 出片模式静态信息（展示用；权威定义 service/dramaclip/engines/narration/pipeline.py 的 MODE_LABELS）。 */

export interface ModeInfoItem {
  readonly mode: string;
  readonly label: string;
  /** 卡片副标题：说「为什么选它」，不说「它怎么做的」。 */
  readonly desc: string;
  /** 该模式自动生成的内容：文案/配音（纯剪辑类无需）。 */
  readonly needs: ('copy' | 'voice')[];
  /**
   * 「交付物形态（投流切片/结尾钩子片/二创回顾）」是否对它生效，默认生效。
   * 长剧情设 false：它的变体轴是「换一段集」而不是「换一种交付形态」，
   * 按形态各出一批只会把同一段集连放多遍。与服务端 `_task_axis_for` 同口径。
   */
  readonly taskScoped?: boolean;
}

/**
 * 命名口径（2026-12-07 两轮裁决）：**模式名沿用旧名**——业主看过新名后明确说
 * 「我还是比较喜欢以前的名称」，所以 label 一个都不改，改名只落在 `desc` 这一层：
 * 副标题从「它怎么做的」换成「它替用户解决什么」。
 * label 必须与 service 的 `pipeline.MODE_LABELS` 逐字一致（那边进 prompt 与日志）。
 */
export const MODE_INFO: readonly ModeInfoItem[] = [
  { mode: 'raw_clip', label: '纯原片剪辑', desc: '不写文案、不配音，几分钟出一条，用来铺量测品', needs: [] },
  { mode: 'intro_narration', label: '片头解说', desc: '前 3 秒决定划不划走，把最炸的放开头', needs: ['copy', 'voice'] },
  { mode: 'cross_narration', label: '交叉解说', desc: '纯解说闷、纯原声看不懂，交替能兼顾', needs: ['copy', 'voice'] },
  { mode: 'ultra_short_hook', label: '超短悬念版', desc: '最短决策路径，专治划走', needs: ['copy', 'voice'] },
  { mode: 'dialogue_narration', label: '剧情解说', desc: '一条片讲完一个完整故事，完播最高', needs: ['copy', 'voice'] },
  { mode: 'full_narration', label: '全片解说', desc: '一部剧一条片，适合盘点号', needs: ['copy', 'voice'] },
  { mode: 'long_story', label: '长剧情', desc: '连着放三集，看到一半就想追全集', needs: ['copy', 'voice'], taskScoped: false },
  { mode: 'dual_host_chat', label: '双人对谈', desc: '像两个真人在推荐，适合做人格号', needs: ['copy', 'voice'] },
  { mode: 'inner_monologue', label: '内心独白', desc: '代入感最强，观众容易「我就是他」', needs: ['copy', 'voice'] },
];

/** 可新建的模式：网格、推荐、批量选择都只看这一份。
 *  （原有一个 `hidden` 过滤层照顾「软下架」；2026-12-07 字幕金句流改为完全下线后，
 *  不再存在"列表里有但不该出现"的模式，过滤层随之删除。） */
export const SELECTABLE_MODES: readonly ModeInfoItem[] = MODE_INFO;

/** 模式 → 中文名；未知模式原样显示（宁可露 id 也不给空白），没有模式时统称「成片」。 */
export function modeLabel(mode: string | undefined): string {
  return MODE_INFO.find((item) => item.mode === mode)?.label ?? mode ?? '成片';
}

/** 模式 → 卡片副标题；未知模式无副标题（不编造）。 */
export function modeDesc(mode: string | undefined): string {
  return MODE_INFO.find((item) => item.mode === mode)?.desc ?? '';
}
