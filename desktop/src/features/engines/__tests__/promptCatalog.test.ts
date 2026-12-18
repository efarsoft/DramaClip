// @vitest-environment node
/** 分组与过滤：组序取首现顺序、认不出的阶段落「其他」、搜索三处命中。 */
import { describe, expect, it } from 'vitest';
import type { PromptInfo } from '@dramaclip/protocol';
import { OTHER_STAGE, filterPrompts, groupPrompts, stageLabel } from '../promptCatalog';

function info(partial: Partial<PromptInfo> & { key: string }): PromptInfo {
  return {
    title: partial.key,
    description: '',
    default: '',
    current: '',
    overridden: false,
    ...partial,
  };
}

const ROWS: readonly PromptInfo[] = [
  info({ key: 'a', stage: 'analysis', title: '题材分类' }),
  info({ key: 'b', stage: 'angles' }),
  info({ key: 'c', stage: 'writing', title: '剧情解说' }),
  info({ key: 'd', stage: 'analysis', title: '冲突打分' }),
];

describe('groupPrompts', () => {
  it('组序 = 首现顺序，组内保持原顺序', () => {
    const groups = groupPrompts(ROWS);
    expect(groups.map((group) => group.stage)).toEqual(['analysis', 'angles', 'writing']);
    expect(groups[0]?.items.map((item) => item.key)).toEqual(['a', 'd']);
  });

  it('缺 stage 与认不出的 stage 都落「其他」，且永远在末尾', () => {
    const groups = groupPrompts([
      info({ key: 'x' }),
      info({ key: 'y', stage: 'writing' }),
      // 故意喂一个协议里不存在的 stage：新老服务的枚举漂移要落「其他」，不能崩
      info({ key: 'z', stage: 'future-stage' as unknown as PromptInfo['stage'] }),
    ]);
    expect(groups.map((group) => group.stage)).toEqual(['writing', OTHER_STAGE]);
    expect(groups.at(-1)?.items.map((item) => item.key)).toEqual(['x', 'z']);
  });

  it('空列表不造出空组', () => {
    expect(groupPrompts([])).toEqual([]);
  });

  it('组名走中文标签，未知阶段显示「其他」', () => {
    expect(stageLabel('analysis')).toBe('分析');
    expect(stageLabel('future-stage')).toBe('其他');
    expect(stageLabel(undefined)).toBe('其他');
  });
});

describe('filterPrompts', () => {
  it('标题、说明、键任一命中即留', () => {
    const rows = [
      info({ key: 'prompt.genre_system', title: '题材分类', description: '判定主导题材' }),
      info({ key: 'prompt.titles_system', title: '候选标题', description: '生成标题与话题' }),
    ];
    expect(filterPrompts(rows, '题材', false).map((row) => row.key)).toEqual(['prompt.genre_system']);
    expect(filterPrompts(rows, '话题', false).map((row) => row.key)).toEqual(['prompt.titles_system']);
    expect(filterPrompts(rows, 'titles', false).map((row) => row.key)).toEqual(['prompt.titles_system']);
  });

  it('当前正文与内置默认正文也参与搜索', () => {
    const rows = [
      info({ key: 'a', current: '把冲突按场景打分' }),
      info({ key: 'b', default: '内置的悬念开场指令' }),
      info({ key: 'c', current: '无关内容' }),
    ];
    expect(filterPrompts(rows, '冲突按场景', false).map((row) => row.key)).toEqual(['a']);
    expect(filterPrompts(rows, '悬念开场', false).map((row) => row.key)).toEqual(['b']);
  });

  it('只看已修改：只留覆盖过的条目', () => {
    const rows = [info({ key: 'a' }), info({ key: 'b', overridden: true })];
    expect(filterPrompts(rows, '', true).map((row) => row.key)).toEqual(['b']);
  });

  it('空白查询与大小写都不影响结果', () => {
    const rows = [info({ key: 'a', title: 'Visual Style' })];
    expect(filterPrompts(rows, '   ', false)).toHaveLength(1);
    expect(filterPrompts(rows, 'visual', false)).toHaveLength(1);
  });
});
