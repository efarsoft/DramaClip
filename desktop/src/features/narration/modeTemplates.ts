/** 模式变体的纯逻辑（0.2.9 C 批）：向导草稿、覆盖差量、可保存判据——不发 RPC。
 *
 *  一条变体 = 基础模式 + 至少一条槽位文案覆盖。服务端只认「非空且与出厂文本不同」
 *  的覆盖，这里的收集口径与它一致：清空输入框=回到出厂文本，不是提交一段空白。 */
import type {
  ModeCardMeta,
  ModesTemplateCreateParams,
  ModeTemplateView,
  PromoTask,
  TemplateBaseInfo,
} from '@dramaclip/protocol';

/** 与服务端 mode_meta.LABEL_MAX_CHARS / DESC_MAX_CHARS 同口径。 */
export const TEMPLATE_LABEL_MAX = 20;
export const TEMPLATE_DESC_MAX = 60;

/** 向导里的一行槽位草稿：基础模式的某张可覆盖卡。 */
export interface BriefDraftRow {
  readonly key: string;
  readonly title: string;
  /** 当前文本：与出厂文本不同即覆盖。 */
  readonly text: string;
  /** 出厂文本（恢复默认=写回它；空输入也按它算）。 */
  readonly defaultText: string;
}

/** 模板质量覆盖草稿：钩子阈值与 L2 劝告开关（L0/L1 不可关闭）。 */
export interface TemplateQualityDraft {
  readonly hook_min_power: string;
  readonly advisory_off: readonly string[];
}

/** 模板草稿（新建与编辑共用一个形状）。 */
export interface TemplateDraft {
  /** 编辑既有模板时才有：新建由服务端发号。 */
  readonly mode: string | null;
  /** 新建时可选；编辑时锁定——模板不换基础模式，换了就是另一张卡。 */
  readonly base: string;
  readonly label: string;
  readonly desc: string;
  readonly briefs: readonly BriefDraftRow[];
  /** 出片参数覆盖：键=服务端可打包白名单内的设置键，空串=不覆盖（跟随默认）。 */
  readonly params: Readonly<Record<string, string>>;
  /** 策略成本覆盖（narration.cost.*），空串=跟随默认。 */
  readonly policy: Readonly<Record<string, string>>;
  /** 质量覆盖：阈值与 L2 劝告开关。 */
  readonly quality: TemplateQualityDraft;
  /** 交付形态默认（非 settings 键）；生成时按选中预设 seed 一次，用户仍可改。 */
  readonly promo_tasks: readonly PromoTask[];
}

/** 三种交付形态（与 planCards / ModePicker 同词，避免又造一套名）。 */
export const PROMO_TASK_OPTIONS: readonly { value: PromoTask; label: string }[] = [
  { value: 'pull_new', label: '投流切片' },
  { value: 'follow_next', label: '结尾钩子片' },
  { value: 'retain', label: '二创回顾' },
];

/** 服务端可打包白名单里，本向导开放编辑的出片参数（其余键走后端、暂不做控件）。 */
export const K_PARAM = 'narration.variants_per_mode';
export const BURN_PARAM = 'subtitle.burn';
export const BGM_PARAM = 'export.bgm';
export const BGM_ENGINE_PARAM = 'bgm.engine';
export const PRESET_PARAM = 'subtitle.default_preset';
export const STYLE_PARAM = 'narration.style_id';

export type ParamKind = 'number' | 'toggle' | 'preset' | 'style' | 'fixed';

export interface TemplateParamSpec {
  readonly key: string;
  readonly title: string;
  readonly kind: ParamKind;
  readonly min?: number;
  readonly max?: number;
  /** kind=fixed 时的固定选项（值域来自服务端代码分支，非臆造）。 */
  readonly options?: readonly { value: string; label: string }[];
}

/** 向导可配的出片参数清单；预设/风格是数据驱动下拉（选项来自后端列表），BGM 来源两档取自 `bgm.py` 实证分支。 */
export const TEMPLATE_PARAM_SPECS: readonly TemplateParamSpec[] = [
  { key: K_PARAM, title: '方案数 K', kind: 'number', min: 1, max: 10 },
  { key: BURN_PARAM, title: '字幕烧录', kind: 'toggle' },
  { key: BGM_PARAM, title: '背景音乐', kind: 'toggle' },
  {
    key: BGM_ENGINE_PARAM,
    title: 'BGM 来源',
    kind: 'fixed',
    options: [
      { value: 'acestep', label: '本地 ACE-Step 生成' },
      { value: 'music_cloud', label: '云端音乐' },
    ],
  },
  { key: PRESET_PARAM, title: '字幕预设', kind: 'preset' },
  { key: STYLE_PARAM, title: '解说风格', kind: 'style' },
];

/** 新建草稿：某基础模式的全部可覆盖卡，文本都是出厂文本（一条覆盖都没有）。 */
export function newTemplateDraft(
  base: string,
  bases: readonly TemplateBaseInfo[],
): TemplateDraft {
  const info = bases.find((item) => item.mode === base);
  const keys = info?.brief_keys ?? [];
  return {
    mode: null,
    base,
    label: '',
    desc: '',
    params: {},
    policy: {},
    quality: { hook_min_power: '', advisory_off: [] },
    promo_tasks: [],
    briefs: keys.map((key) => ({
      key,
      title: info?.brief_titles[key] ?? key,
      text: info?.brief_defaults[key] ?? '',
      defaultText: info?.brief_defaults[key] ?? '',
    })),
  };
}

/** 编辑草稿：现值来自变体视图；键序跟服务端的白名单清单走。 */
export function templateDraftOf(
  view: ModeTemplateView,
  bases: readonly TemplateBaseInfo[],
): TemplateDraft {
  const info = bases.find((item) => item.mode === view.base);
  const keys = info?.brief_keys ?? Object.keys(view.brief_defaults);
  return {
    mode: view.mode,
    base: view.base,
    label: view.label,
    desc: view.desc,
    params: { ...view.params },
    policy: { ...(view.policy ?? {}) },
    quality: {
      hook_min_power:
        view.quality?.hook_min_power === undefined ? '' : String(view.quality.hook_min_power),
      advisory_off: [...(view.quality?.advisory_off ?? [])],
    },
    promo_tasks: [...view.promo_tasks],
    briefs: keys.map((key) => {
      const defaultText = view.brief_defaults[key] ?? info?.brief_defaults[key] ?? '';
      return {
        key,
        title: info?.brief_titles[key] ?? key,
        text: view.briefs[key] ?? defaultText,
        defaultText,
      };
    }),
  };
}

/** 真正要提交的覆盖：非空、且与出厂文本不同。 */
export function collectBriefs(rows: readonly BriefDraftRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    const text = row.text.trim();
    if (text !== '' && text !== row.defaultText.trim()) out[row.key] = text;
  }
  return out;
}

/** 这一行当前算不算覆盖（「已改」芯片依据）：清空=没改。 */
export function briefRowChanged(row: BriefDraftRow): boolean {
  const text = row.text.trim();
  return text !== '' && text !== row.defaultText.trim();
}

/** 真正要提交的出片参数：去掉空串（空=不覆盖，跟随默认）。 */
export function collectParams(params: Readonly<Record<string, string>>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(params)) {
    const text = value.trim();
    if (text !== '') out[key] = text;
  }
  return out;
}

/** 可保存判据：空串=可保存；否则是给用户看的原因（与服务端的拒绝理由同口径）。 */
export function collectPolicy(policy: Readonly<Record<string, string>>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(policy)) {
    const text = value.trim();
    if (text !== '') out[key] = text;
  }
  return out;
}

export function collectQuality(quality: TemplateQualityDraft): {
  hook_min_power?: number;
  advisory_off?: string[];
} {
  const out: { hook_min_power?: number; advisory_off?: string[] } = {};
  const hook = quality.hook_min_power.trim();
  if (hook !== '') out.hook_min_power = Number(hook);
  if (quality.advisory_off.length > 0) out.advisory_off = [...quality.advisory_off];
  return out;
}

export function templateProblem(draft: TemplateDraft): string {
  if (draft.base === '') return '先选一个基础模式';
  const label = draft.label.trim();
  if (label === '') return '给这张卡起个名字';
  if (label.length > TEMPLATE_LABEL_MAX) return `名字最多 ${String(TEMPLATE_LABEL_MAX)} 字`;
  if (draft.desc.trim().length > TEMPLATE_DESC_MAX) {
    return `副标题最多 ${String(TEMPLATE_DESC_MAX)} 字`;
  }
  const hasBrief = Object.keys(collectBriefs(draft.briefs)).length > 0;
  const hasParam = Object.keys(collectParams(draft.params)).length > 0;
  const hasPolicy = Object.keys(collectPolicy(draft.policy)).length > 0;
  const hasQuality = Object.keys(collectQuality(draft.quality)).length > 0;
  const hasPromo = draft.promo_tasks.length > 0;
  if (!hasBrief && !hasParam && !hasPolicy && !hasQuality && !hasPromo) {
    return '至少改一条槽位文案、出片参数、策略、质量或交付形态——都不改，它就和基础模式没有区别';
  }
  return '';
}

/** 已改项总数（提示词 + 参数 + 策略 + 质量）：向导页脚的计数依据。 */
export function changedTotal(draft: TemplateDraft): number {
  const quality = collectQuality(draft.quality);
  return (
    Object.keys(collectBriefs(draft.briefs)).length +
    Object.keys(collectParams(draft.params)).length +
    Object.keys(collectPolicy(draft.policy)).length +
    (quality.hook_min_power === undefined ? 0 : 1) +
    (quality.advisory_off?.length ?? 0)
  );
}

/** 提交给 create/update/validate 的模板字段：空策略/质量不占键。 */
export function templatePayload(draft: TemplateDraft): ModesTemplateCreateParams {
  const policy = collectPolicy(draft.policy);
  const quality = collectQuality(draft.quality);
  return {
    base: draft.base,
    label: draft.label.trim(),
    desc: draft.desc.trim(),
    briefs: collectBriefs(draft.briefs),
    params: collectParams(draft.params),
    promo_tasks: [...draft.promo_tasks],
    ...(Object.keys(policy).length > 0 ? { policy } : {}),
    ...(Object.keys(quality).length > 0 ? { quality } : {}),
  };
}

/** 管理弹窗只管内置卡：变体卡跟在基础卡后面、不可拖动排序，混进草稿会把位次算错。 */
export function builtinCards(cards: readonly ModeCardMeta[]): ModeCardMeta[] {
  return cards.filter((card) => card.template_of === null);
}
