/** 模式变体纯逻辑：向导草稿、覆盖差量、可保存判据（0.2.9 C 批）。 */
import { describe, expect, it } from 'vitest';
import type { ModeCardMeta, ModeTemplateView, TemplateBaseInfo } from '@dramaclip/protocol';
import {
  builtinCards,
  briefRowChanged,
  changedTotal,
  collectBriefs,
  collectParams,
  collectPolicy,
  collectQuality,
  K_PARAM,
  newTemplateDraft,
  templateDraftOf,
  templatePayload,
  templateProblem,
} from '../modeTemplates';

const INTRO: TemplateBaseInfo = {
  mode: 'intro_narration',
  brief_keys: ['brief.intro_hook', 'brief.cta_intro'],
  brief_defaults: { 'brief.intro_hook': '出厂钩子', 'brief.cta_intro': '出厂收尾' },
  brief_titles: { 'brief.intro_hook': '片头钩子', 'brief.cta_intro': '片头解说·收尾' },
};

const FULL: TemplateBaseInfo = {
  mode: 'full_narration',
  brief_keys: ['brief.role_identity', 'brief.cta_full'],
  brief_defaults: { 'brief.role_identity': '全片身份', 'brief.cta_full': '全片收尾' },
  brief_titles: { 'brief.role_identity': '角色档·身份与目标', 'brief.cta_full': '全片解说·收尾' },
};

const BASES = [INTRO, FULL];

function view(extra: Partial<ModeTemplateView> = {}): ModeTemplateView {
  return {
    mode: 't_0a1b2c3d',
    base: 'intro_narration',
    label: '片头·悬念加强版',
    desc: '钩子更狠',
    briefs: { 'brief.intro_hook': '第一句必须是悬念问句' },
    params: {},
    promo_tasks: [],
    brief_defaults: INTRO.brief_defaults,
    archived: false,
    ...extra,
  };
}

describe('modeTemplates', () => {
  it('新建草稿：某基础模式的全部可覆盖卡，文本都是出厂文本', () => {
    const draft = newTemplateDraft('intro_narration', BASES);
    expect(draft.mode).toBeNull();
    expect(draft.base).toBe('intro_narration');
    expect(draft.label).toBe('');
    expect(draft.briefs.map((row) => [row.key, row.title, row.text])).toEqual([
      ['brief.intro_hook', '片头钩子', '出厂钩子'],
      ['brief.cta_intro', '片头解说·收尾', '出厂收尾'],
    ]);
    expect(newTemplateDraft('raw_clip', BASES).briefs).toEqual([]);
  });

  it('编辑草稿：现值来自变体视图，没改过的卡显示出厂文本，键序跟白名单清单', () => {
    const draft = templateDraftOf(view(), BASES);
    expect([draft.mode, draft.base, draft.label]).toEqual([
      't_0a1b2c3d',
      'intro_narration',
      '片头·悬念加强版',
    ]);
    expect(draft.briefs.map((row) => [row.key, row.text, briefRowChanged(row)])).toEqual([
      ['brief.intro_hook', '第一句必须是悬念问句', true],
      ['brief.cta_intro', '出厂收尾', false],
    ]);
  });

  it('只提交非空且与出厂不同的卡：清空=回到出厂，不是提交一段空白', () => {
    const draft = templateDraftOf(view({ briefs: { 'brief.intro_hook': '   ', 'brief.cta_intro': '只留缺口' } }), BASES);
    expect(collectBriefs(draft.briefs)).toEqual({ 'brief.cta_intro': '只留缺口' });
    expect(collectBriefs(newTemplateDraft('intro_narration', BASES).briefs)).toEqual({});
  });

  it('可保存判据按顺序报第一个问题，与服务端的拒绝理由同口径', () => {
    expect(templateProblem(newTemplateDraft('', BASES))).toContain('先选一个基础模式');
    const noName = newTemplateDraft('intro_narration', BASES);
    expect(templateProblem(noName)).toContain('起个名字');
    const hook = noName.briefs[0];
    if (hook === undefined) throw new Error('草稿缺钩子卡');
    const named = {
      ...noName,
      label: '片头·悬念加强版',
      briefs: [{ ...hook, text: '悬念问句' }, ...noName.briefs.slice(1)],
    };
    expect(templateProblem(named)).toBe('');
    expect(templateProblem({ ...named, label: '字'.repeat(21) })).toContain('最多 20 字');
    expect(templateProblem({ ...named, desc: '字'.repeat(61) })).toContain('最多 60 字');
    const untouched = { ...noName, label: '只改名' };
    expect(templateProblem(untouched)).toContain('至少改一条槽位文案');
  });

  it('管理弹窗只取内置卡：变体卡不进排序草稿', () => {
    const card = (mode: string, templateOf: string | null): ModeCardMeta => ({
      mode,
      label: mode,
      desc: '',
      needs: [],
      task_scoped: true,
      hidden: false,
      order: 0,
      overridden: false,
      params: {},
      promo_tasks: [],
      template_of: templateOf,
    });
    expect(builtinCards([card('intro_narration', null), card('t_0a1b2c3d', 'intro_narration')])).toEqual([
      card('intro_narration', null),
    ]);
  });

  it('collectParams 去掉空值（空=跟随默认，不提交）', () => {
    expect(collectParams({ [K_PARAM]: '5', 'subtitle.burn': '', 'export.bgm': '   ' })).toEqual({
      [K_PARAM]: '5',
    });
  });

  it('合并判据：只配出片参数（不改任何提示词）也算可保存', () => {
    const draft = templateDraftOf(view({ briefs: {}, params: { [K_PARAM]: '4' } }), BASES);
    expect(templateProblem(draft)).toBe('');
    expect(changedTotal(draft)).toBe(1);
  });

  it('提示词、参数、交付形态都不改：不可保存', () => {
    const draft = templateDraftOf(view({ briefs: {}, params: {} }), BASES);
    expect(templateProblem(draft)).toMatch(/至少改一条.*出片参数.*交付形态/);
    expect(changedTotal(draft)).toBe(0);
  });
});


describe('policy/quality 覆盖', () => {
  it('新建草稿策略/质量为默认空；policy-only / quality-only 也算可保存', () => {
    const base = newTemplateDraft('long_story', BASES);
    expect(base.policy).toEqual({});
    expect(base.quality).toEqual({ hook_min_power: '', advisory_off: [] });
    expect(templateProblem({ ...base, label: '只改策略', policy: { 'narration.cost.long_max_episodes': '4' } })).toBe('');
    expect(templateProblem({ ...base, label: '只改质量', quality: { hook_min_power: '7.5', advisory_off: ['MODE_ORDER_INVERTED'] } })).toBe('');
  });

  it('collectPolicy/collectQuality 去空，templatePayload 仅在非空时带策略/质量键', () => {
    const draft = templateDraftOf(view({ policy: { 'narration.cost.long_max_episodes': '4' }, quality: { hook_min_power: 7.5, advisory_off: ['MODE_ORDER_INVERTED'] } }), BASES);
    expect(collectPolicy({ a: ' 1 ', b: '  ' })).toEqual({ a: '1' });
    expect(collectQuality({ hook_min_power: '8', advisory_off: ['MODE_ORDER_INVERTED'] })).toEqual({ hook_min_power: 8, advisory_off: ['MODE_ORDER_INVERTED'] });
    expect(collectQuality({ hook_min_power: '', advisory_off: [] })).toEqual({});
    expect(draft.policy).toEqual({ 'narration.cost.long_max_episodes': '4' });
    expect(templatePayload({ ...draft, label: '带策略', briefs: [] })).toMatchObject({
      policy: { 'narration.cost.long_max_episodes': '4' },
      quality: { hook_min_power: 7.5, advisory_off: ['MODE_ORDER_INVERTED'] },
    });
    expect('policy' in templatePayload(newTemplateDraft('intro_narration', BASES))).toBe(false);
  });
});
