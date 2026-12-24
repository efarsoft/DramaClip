// @vitest-environment jsdom
/**
 * 规划规模偏好：默认模式回退、K 钳制、JSON 脏值与失效模式剔除、按项目持久化。
 */
import { beforeEach, describe, expect, it } from 'vitest';
import {
  DEFAULT_PLAN_K,
  MAX_PLAN_K,
  clampPlanK,
  defaultPlanModes,
  readPlanScope,
  writePlanScope,
} from '../planScopePrefs';

const MODES = ['cross_narration', 'dialogue_narration', 'raw_clip'];

beforeEach(() => {
  window.localStorage.clear();
});

describe('defaultPlanModes', () => {
  it('优先剧情解说', () => {
    expect(defaultPlanModes(MODES)).toEqual(['dialogue_narration']);
  });

  it('首选被隐藏时回退到菜单第一个', () => {
    expect(defaultPlanModes(['raw_clip', 'cross_narration'])).toEqual(['raw_clip']);
  });

  it('菜单为空时返回空数组，交由 UI 阻止提交', () => {
    expect(defaultPlanModes([])).toEqual([]);
  });
});

describe('clampPlanK', () => {
  it.each([
    [undefined, DEFAULT_PLAN_K],
    ['3', DEFAULT_PLAN_K],
    [0, 1],
    [99, MAX_PLAN_K],
    [2.9, 2],
  ])('脏值 %p 收敛为 %p', (raw, expected) => {
    expect(clampPlanK(raw)).toBe(expected);
  });
});

describe('readPlanScope', () => {
  it('无记录时返回默认规模', () => {
    expect(readPlanScope('p1', MODES)).toEqual({
      modes: ['dialogue_narration'],
      k: DEFAULT_PLAN_K,
    });
  });

  it('读取已保存的合法选择并去重', () => {
    window.localStorage.setItem(
      'dramaclip.autopilot.plan.p1',
      JSON.stringify({ modes: ['raw_clip', 'raw_clip', 'cross_narration'], k: 3 }),
    );
    expect(readPlanScope('p1', MODES)).toEqual({
      modes: ['raw_clip', 'cross_narration'],
      k: 3,
    });
  });

  it('剔除已隐藏/退役模式；全部失效时回退默认', () => {
    window.localStorage.setItem(
      'dramaclip.autopilot.plan.p1',
      JSON.stringify({ modes: ['retired_mode'], k: 2 }),
    );
    expect(readPlanScope('p1', MODES).modes).toEqual(['dialogue_narration']);
  });

  it('JSON 损坏或字段类型错误时回退默认而不是抛错', () => {
    window.localStorage.setItem('dramaclip.autopilot.plan.p1', '{not-json');
    expect(readPlanScope('p1', MODES)).toEqual({
      modes: ['dialogue_narration'],
      k: DEFAULT_PLAN_K,
    });
    window.localStorage.setItem(
      'dramaclip.autopilot.plan.p2',
      JSON.stringify({ modes: 'nope', k: 99 }),
    );
    expect(readPlanScope('p2', MODES)).toEqual({
      modes: ['dialogue_narration'],
      k: MAX_PLAN_K,
    });
  });

  it('无 projectId 时不落存储，只返回默认', () => {
    expect(writePlanScope('', { modes: ['raw_clip'], k: 2 })).toEqual({
      modes: ['raw_clip'],
      k: 2,
    });
    expect(window.localStorage.length).toBe(0);
  });
});

describe('writePlanScope', () => {
  it('收敛空模式与越界 K 后写回', () => {
    const saved = writePlanScope('p1', { modes: [], k: 99 });
    expect(saved).toEqual({ modes: [], k: MAX_PLAN_K });
    expect(
      JSON.parse(window.localStorage.getItem('dramaclip.autopilot.plan.p1') ?? '{}'),
    ).toEqual({ modes: [], k: MAX_PLAN_K });
  });
});
