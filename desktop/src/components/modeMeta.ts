/** 模式卡元数据（0.2.9 A 批起可配置）：静态默认表 + 服务端合并视图的读写口。
 *
 * label/desc/hidden/order 用户可改（`modes.meta.*` RPC，服务端单源，覆盖存
 * settings 的 `modes.meta_json`）。本文件的 MODE_INFO 只是「合并视图还没拉到 /
 * 拉取失败」时的兜底默认——与服务端 `mode_meta._DEFAULTS` 逐字一致，两侧契约
 * 用例各钉一半（本文件由 modeMetaContract 钉，服务端由 test_modes_meta 钉）。
 *
 * 读法纪律：展示一律走 `useModeCards()`（组件里，响应式）或 `modeCards()`
 * （纯函数工具里）；只有「按模式身份取色」这类与展示序无关的用途才直读
 * MODE_INFO——排序是展示属性，身份色不能跟着排序漂。
 */
import { create } from 'zustand';
import type { ModeCardMeta, ModeTemplateView, TemplateBaseInfo } from '@dramaclip/protocol';
import { modesApi } from '../services/client';

export interface ModeInfoItem {
  readonly mode: string;
  readonly label: string;
  /** 卡片副标题：说「为什么选它」，不说「它怎么做的」。 */
  readonly desc: string;
  /** 该模式自动生成的内容：文案/配音（纯剪辑类无需）。 */
  readonly needs: ('copy' | 'voice')[];
}

/**
 * 命名口径（2026-12-07 两轮裁决）：**模式名沿用旧名**——业主看过新名后明确说
 * 「我还是比较喜欢以前的名称」。0.2.9 起默认值单源在服务端 mode_meta，本表是
 * 它的逐字镜像（兜底用）；用户改名后展示走合并视图，本表不再进卡片网格。
 */
export const MODE_INFO: readonly ModeInfoItem[] = [
  { mode: 'raw_clip', label: '纯原片剪辑', desc: '不写文案、不配音，几分钟出一条，用来铺量测品', needs: [] },
  { mode: 'intro_narration', label: '片头解说', desc: '前 3 秒决定划不划走，把最炸的放开头', needs: ['copy', 'voice'] },
  { mode: 'cross_narration', label: '交叉解说', desc: '纯解说闷、纯原声看不懂，交替能兼顾', needs: ['copy', 'voice'] },
  { mode: 'dialogue_narration', label: '剧情解说', desc: '讲清一段完整冲突，结局留钩，完播高', needs: ['copy', 'voice'] },
  { mode: 'full_narration', label: '全片解说', desc: '一部剧一条高密解说，关键结局留原剧', needs: ['copy', 'voice'] },
  { mode: 'long_story', label: '长剧情', desc: '连着放三集，看到一半就想追全集', needs: ['copy', 'voice'] },
  { mode: 'dual_host_chat', label: '双人对谈', desc: '像两个真人在推荐，适合做人格号', needs: ['copy', 'voice'] },
  { mode: 'inner_monologue', label: '内心独白', desc: '代入感最强，观众容易「我就是他」', needs: ['copy', 'voice'] },
];

/** 静态默认的合并视图形状（task_scoped 服务端派生，前端兜底口径：仅长剧情豁免）。 */
const DEFAULT_CARDS: readonly ModeCardMeta[] = MODE_INFO.map((item, index) => ({
  mode: item.mode,
  label: item.label,
  desc: item.desc,
  needs: item.needs,
  task_scoped: item.mode !== 'long_story',
  hidden: false,
  order: index,
  overridden: false,
  params: {},
  promo_tasks: [],
  template_of: null,
  source: 'builtin',
}));

interface ModeMetaState {
  /** 服务端合并视图；null=还没拉到（落 DEFAULT_CARDS 兜底）。 */
  cards: readonly ModeCardMeta[] | null;
  /** 全部用户模板（含已归档）：向导的编辑数据源；拉不到就是空表（兜底态没有模板）。 */
  templates: readonly ModeTemplateView[];
  /** 全部出厂内置模板（8 张身份模板 + 内置模板卡）；拉不到就是空表。 */
  builtinTemplates: readonly ModeTemplateView[];
  /** 能带模板的基础模式及其可覆盖的 brief 卡键。 */
  templateBases: readonly TemplateBaseInfo[];
  /** 模板导出/导入 schema 版本。 */
  schemaVersion: number;
  /** refresh 是否已收场（成败都算）：避免失败后反复弹加载态。 */
  settled: boolean;
  refresh: () => Promise<void>;
}

export const useModeMetaStore = create<ModeMetaState>((set) => ({
  cards: null,
  templates: [],
  builtinTemplates: [],
  templateBases: [],
  schemaVersion: 1,
  settled: false,
  refresh: async () => {
    try {
      const result = await modesApi.list();
      set({
        cards: result.modes,
        templates: result.templates,
        builtinTemplates: result.builtin_templates ?? [],
        templateBases: result.template_bases,
        schemaVersion: result.schema_version ?? 1,
        settled: true,
      });
    } catch {
      // 拉不到就守默认表：八张卡不能因为一次 RPC 失败消失
      set({ settled: true });
    }
  },
}));

/** 组件里的合并视图（响应式）：未拉到时落静态默认，拉到后按服务端 order 出卡。 */
export function useModeCards(): readonly ModeCardMeta[] {
  return useModeMetaStore((state) => state.cards) ?? DEFAULT_CARDS;
}

/** 组件里的用户模板清单（响应式，含已归档）。 */
export function useModeTemplates(): readonly ModeTemplateView[] {
  return useModeMetaStore((state) => state.templates);
}

/** 组件里的出厂内置模板清单（响应式）。 */
export function useBuiltinTemplates(): readonly ModeTemplateView[] {
  return useModeMetaStore((state) => state.builtinTemplates);
}

/** 组件里的「能带变体的基础模式」清单（响应式）。 */
export function useModeTemplateBases(): readonly TemplateBaseInfo[] {
  return useModeMetaStore((state) => state.templateBases);
}

/** 纯函数读（无 hooks 上下文用）：store 有合并视图用之，否则默认表。 */
export function modeCards(): readonly ModeCardMeta[] {
  return useModeMetaStore.getState().cards ?? DEFAULT_CARDS;
}

/** 可选面 = 合并视图剔除软下架（hidden 只是藏卡，历史方案照常渲染）。 */
export function selectableModeCards(): readonly ModeCardMeta[] {
  return modeCards().filter((card) => !card.hidden);
}

/** 卡片的引擎身份：变体归到它的基础模式，内置卡就是自己；未知 id 原样返回。 */
export function baseModeOf(mode: string): string {
  return modeCards().find((item) => item.mode === mode)?.template_of ?? mode;
}

/** 是不是用户造的变体卡（id 形状即可判定：服务端发号 `v_` + 8 位十六进制）。 */
export function isTemplateMode(mode: string | undefined): boolean {
  return mode !== undefined && /^t_[0-9a-f]{8}$/.test(mode);
}

/** 模式 → 中文名；未知模式原样显示（宁可露 id 也不给空白），没有模式时统称「成片」。 */
export function modeLabel(mode: string | undefined): string {
  if (mode === undefined) return '成片';
  return modeCards().find((item) => item.mode === mode)?.label ?? mode;
}

/** 模式 → 卡片副标题；未知模式无副标题（不编造）。 */
export function modeDesc(mode: string | undefined): string {
  return modeCards().find((item) => item.mode === mode)?.desc ?? '';
}
