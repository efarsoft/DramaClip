/** 剧集档案块文案：三态各说下一步，不许用「异常」这种没有动作的词。 */
import { describe, expect, it } from 'vitest';
import { storyBibleNote } from '../storyBible';

describe('storyBibleNote', () => {
  it('还没建时说下一步是点按钮', () => {
    expect(storyBibleNote({ present: false, stale: null })).toContain('还没建');
  });

  it('可用时给集数与有名字的人数', () => {
    const note = storyBibleNote({
      present: true,
      stale: false,
      payload: {
        analyzed_episodes: 20,
        characters: [
          { canonical: '石头', named: true },
          { canonical: '角色A（第3集）', named: false },
        ],
      },
    } as never);
    expect(note).toContain('20 集');
    expect(note).toContain('1/2 人有名字');
    expect(note).not.toContain('重算');
  });

  it('过期时说「分析更新过」并给出动作，不说出错', () => {
    const note = storyBibleNote({
      present: true,
      stale: true,
      payload: { analyzed_episodes: 8, characters: [] },
    } as never);
    expect(note).toContain('分析更新过');
    expect(note).toContain('重算');
    expect(note).not.toContain('错误');
  });

  it('读不到时不吓人：明说不影响出片', () => {
    expect(storyBibleNote(null)).toContain('不影响出片');
  });
});

