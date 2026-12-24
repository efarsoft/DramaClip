// @vitest-environment jsdom
/**
 * 方案卡尺寸兼容回归（2026-12-04 实机反馈：1696×1058 下卡片文字整屏穿透）。
 *
 * 根因不是文字截断写错，而是 Card 根节点被写成 `display:flex`：
 * antd 的 `.ant-card-body` 于是成为 flex item，默认 `min-width:auto` 不允许它
 * 窄于内容最小宽度；卡内 nowrap 的钩子/理由/关系行把正文撑到 710px（列宽 288px），
 * 正文溢出卡片边框、直接压到相邻卡上。实测溢出 422px、整页横向溢出 399px。
 *
 * 这里钉三条：根节点不是 flex 容器、正文可收缩、栅格列宽不会顶出容器。
 */
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { PlanCard } from '../PlanCard';
import { PlanPickList } from '../PlanPickList';

afterEach(() => {
  cleanup();
});

function longPlan(): NarrationPlan {
  return {
    id: 'p1',
    project_id: 'proj',
    narration_mode: 'cross_narration',
    episode_ids: ['e1', 'e2', 'e3'],
    plan_data: {
      mode: 'cross_narration',
      timeline: [{ episode_id: 'e1', start: 0, end: 30, audio: 'narration' }],
      narration_texts: [{ id: 'n0', text: '九十万元到手还骑破电动车，全村驾他半夜偷卖猪，先用尾巴反复，再回环拦路与偷卖。' }],
      spine: {
        protagonist: '林川',
        goal: '把偷卖的猪赎回来',
        counterpart: '村长',
        cliffhanger: '债主堵在门口',
        relationships: [
          { source: '林川', target: '老林', relation: '父子' },
          { source: '林川', target: '村长', relation: '村霸' },
        ],
        evidence_props: [{ prop_id: 'prop-1', name: '破电动车', status: '亮出' }],
      },
    },
    status: 'ready',
    created_at: 0,
    angle: '全村拦路逼二十二',
    angle_reason: '这条角度把「钱到手却不敢花」的反差放在最前，观众第一秒就知道主角在装穷。',
  };
}

const idleQueue = { submitting: false, rejected: [], error: '', autoReport: null, clearAutoReport: vi.fn(), run: vi.fn(), runQuick: vi.fn(() => Promise.resolve(true)), runAutoBatch: vi.fn(() => Promise.resolve(true)), rerollOne: vi.fn(() => Promise.resolve()) };
const idleBatch = {
  planning: false,
  percent: 0,
  stageText: '',
  error: '',
  failDetail: '',
  batchId: null,
  spec: null,
  run: vi.fn(),
  rerollOne: vi.fn(() => Promise.resolve()),
  rerollMany: vi.fn(() => Promise.resolve()),
  cancel: vi.fn(),
};

/** 找不到就抛：断言失败点比 `as` 强转更靠前，也不会触发 lint 的断言禁令。 */
function mustElement(root: ParentNode, selector: string): HTMLElement {
  const node = root.querySelector<HTMLElement>(selector);
  if (node === null) throw new Error(`测试断言缺失元素：${selector}`);
  return node;
}

it('方案卡根节点不是 flex 容器，正文可收缩到列宽', () => {
  const { container } = render(
    <PlanCard plan={longPlan()} checked={false} recommended={false} onToggle={() => { /* noop */ }} />,
  );
  const card = mustElement(container, '.ant-card');
  const body = mustElement(card, '.ant-card-body');
  expect(card.style.display).not.toBe('flex');
  expect(body.style.minWidth).toBe('0px');
});

it('方案卡栅格列宽取 min(280px, 100%)，窄窗口不顶出横向滚动', () => {
  const { container } = render(
    <PlanPickList batch={{ ...idleBatch, plans: [longPlan()] }} queue={idleQueue} episodeCount={3} avgBytes={null} />,
  );
  const grid = Array.from(container.querySelectorAll('div')).find((node) =>
    node.style.gridTemplateColumns.includes('auto-fill'),
  );
  expect(grid?.style.gridTemplateColumns).toContain('minmax(min(280px, 100%), 1fr)');
});
