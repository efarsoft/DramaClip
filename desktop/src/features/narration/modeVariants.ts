/** 模式变体的纯逻辑（0.2.9 C 批）：向导草稿、覆盖差量、可保存判据——不发 RPC。
 *
 *  一条变体 = 基础模式 + 至少一条槽位文案覆盖。服务端只认「非空且与出厂文本不同」
 *  的覆盖，这里的收集口径与它一致：清空输入框=回到出厂文本，不是提交一段空白。 */
import type { ModeCardMeta, ModeVariantView, VariantBaseInfo } from '@dramaclip/protocol';

/** 与服务端 mode_meta.LABEL_MAX_CHARS / DESC_MAX_CHARS 同口径。 */
export const VARIANT_LABEL_MAX = 20;
export const VARIANT_DESC_MAX = 60;

/** 向导里的一行槽位草稿：基础模式的某张可覆盖卡。 */
export interface BriefDraftRow {
  readonly key: string;
  readonly title: string;
  /** 当前文本：与出厂文本不同即覆盖。 */
  readonly text: string;
  /** 出厂文本（恢复默认=写回它；空输入也按它算）。 */
  readonly defaultText: string;
}

/** 变体草稿（新建与编辑共用一个形状）。 */
export interface VariantDraft {
  /** 编辑既有变体时才有：新建由服务端发号。 */
  readonly mode: string | null;
  /** 新建时可选；编辑时锁定——变体不换基础模式，换了就是另一张卡。 */
  readonly base: string;
  readonly label: string;
  readonly desc: string;
  readonly briefs: readonly BriefDraftRow[];
}

/** 新建草稿：某基础模式的全部可覆盖卡，文本都是出厂文本（一条覆盖都没有）。 */
export function newVariantDraft(
  base: string,
  bases: readonly VariantBaseInfo[],
): VariantDraft {
  const info = bases.find((item) => item.mode === base);
  const keys = info?.brief_keys ?? [];
  return {
    mode: null,
    base,
    label: '',
    desc: '',
    briefs: keys.map((key) => ({
      key,
      title: info?.brief_titles[key] ?? key,
      text: info?.brief_defaults[key] ?? '',
      defaultText: info?.brief_defaults[key] ?? '',
    })),
  };
}

/** 编辑草稿：现值来自变体视图；键序跟服务端的白名单清单走。 */
export function variantDraftOf(
  view: ModeVariantView,
  bases: readonly VariantBaseInfo[],
): VariantDraft {
  const info = bases.find((item) => item.mode === view.base);
  const keys = info?.brief_keys ?? Object.keys(view.brief_defaults);
  return {
    mode: view.mode,
    base: view.base,
    label: view.label,
    desc: view.desc,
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

/** 可保存判据：空串=可保存；否则是给用户看的原因（与服务端的拒绝理由同口径）。 */
export function variantProblem(draft: VariantDraft): string {
  if (draft.base === '') return '先选一个基础模式';
  const label = draft.label.trim();
  if (label === '') return '给这张卡起个名字';
  if (label.length > VARIANT_LABEL_MAX) return `名字最多 ${String(VARIANT_LABEL_MAX)} 字`;
  if (draft.desc.trim().length > VARIANT_DESC_MAX) {
    return `副标题最多 ${String(VARIANT_DESC_MAX)} 字`;
  }
  if (Object.keys(collectBriefs(draft.briefs)).length === 0) {
    return '至少改一条槽位文案——一条都不改，它就和基础模式没有区别';
  }
  return '';
}

/** 管理弹窗只管内置卡：变体卡跟在基础卡后面、不可拖动排序，混进草稿会把位次算错。 */
export function builtinCards(cards: readonly ModeCardMeta[]): ModeCardMeta[] {
  return cards.filter((card) => card.variant_of === null);
}
