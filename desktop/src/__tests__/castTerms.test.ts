// @vitest-environment node
/**
 * 本集叫法（前端只读实现）与服务端 hotwords.cast_terms 同口径：
 * 冒号前缀优先、代词不算、不带冒号的称呼要两次以上、只给词不给归属。
 */
import { describe, expect, it } from 'vitest';
import { castTermsOf } from '../features/analysis/castTerms';

describe('castTermsOf', () => {
  it('冒号前缀排前面，代词做前缀不算', () => {
    const terms = castTermsOf(['大哥：洗头不？', '大哥：进来坐嘛。', '老板：按摩不？', '你们：别走啊']);
    expect(terms.slice(0, 2)).toEqual(['大哥', '老板']);
    expect(terms).not.toContain('你们');
  });

  it('不带冒号、被喊两次以上的称呼也算', () => {
    const terms = castTermsOf(['老公我害怕', '老公你别走', '妈妈']);
    expect(terms).toContain('老公');
    expect(terms).not.toContain('妈妈');
  });

  it('只给词不给归属：一个人冒出三个呼语就都留着', () => {
    const terms = castTermsOf([
      '大哥：走的那天我磕了三个头',
      '老板：进来坐',
      '先生：您慢走',
    ]);
    expect(new Set(terms)).toEqual(new Set(['大哥', '老板', '先生']));
  });

  it('空输入与纯白台词都回空表', () => {
    expect(castTermsOf([])).toEqual([]);
    expect(castTermsOf(['你走不走？', '我不走。'])).toEqual([]);
  });
});
