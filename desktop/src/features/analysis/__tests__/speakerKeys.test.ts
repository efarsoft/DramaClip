/** 映射键规则（P1-3）：前端唯一定义点的行为与「查表顺序」。
 *
 * 服务端同口径在 `engines/analysis/speaker_identity.py`。两边各拼一遍已经出过事：
 * 五处查表顺序不一致，谁先漂谁就静默认错人。
 */
import { expect, it } from 'vitest';
import { parseSpeakerKey, speakerKeyOf, speakerNameOf } from '../speakerKeys';

it('键带集号：同一个标签在不同集是两个键', () => {
  expect(speakerKeyOf(1, '角色A')).toBe('1|角色A');
  expect(speakerKeyOf(9, '角色A')).not.toBe(speakerKeyOf(1, '角色A'));
});

it('解析只认带集号的形式，人工裸键返回 null', () => {
  expect(parseSpeakerKey('9|角色A')).toEqual({ episode: 9, label: '角色A' });
  expect(parseSpeakerKey('角色A')).toBeNull();
  expect(parseSpeakerKey('abc|角色A')).toBeNull();
  expect(parseSpeakerKey('1|')).toBeNull();
});

it('查名字：带集号键优先，回落裸标签', () => {
  const mapping = { '1|角色A': '石头', '9|角色A': '苏婉清', 角色B: '大哥' };
  expect(speakerNameOf(mapping, 1, '角色A')).toBe('石头');
  expect(speakerNameOf(mapping, 9, '角色A')).toBe('苏婉清');
  expect(speakerNameOf(mapping, 2, '角色A')).toBeUndefined();
  expect(speakerNameOf(mapping, 2, '角色B')).toBe('大哥');
  expect(speakerNameOf(undefined, 1, '角色A')).toBeUndefined();
});

it('空串不是名字：不把说话人染成空白', () => {
  expect(speakerNameOf({ '1|角色A': '', 角色A: '石头' }, 1, '角色A')).toBe('石头');
  expect(speakerNameOf({ '1|角色A': '  ' }, 1, '角色A')).toBeUndefined();
});