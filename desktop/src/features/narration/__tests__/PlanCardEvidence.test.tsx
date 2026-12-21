// @vitest-environment jsdom
/**
 * warn 证据档的方案卡标记：服务端把未接地引文放进 plan_data.evidence_warnings，
 * 卡片必须给出可见的「证据待核」提示；无警告（严格/宽松通过或旧库行）不占行。
 */
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { PlanCard } from '../PlanCard';

afterEach(() => {
  cleanup();
});

function plan(evidenceWarnings?: string[]): NarrationPlan {
  return {
    id: 'p-ev',
    project_id: 'proj',
    narration_mode: 'full_narration',
    episode_ids: ['e1'],
    plan_data: {
      mode: 'full_narration',
      timeline: [],
      narration_texts: [],
      ...(evidenceWarnings !== undefined ? { evidence_warnings: evidenceWarnings } : {}),
    },
    status: 'ready',
    created_at: 0,
    angle: '弼马温官位之谜',
  };
}

it('有证据警告时卡面显示「证据待核」与条数，完整原因挂 title', () => {
  const warnings = ['1 句支撑台词未能在转写中核实，已从证据中移除：“弼马温”'];
  const { container } = render(
    <PlanCard plan={plan(warnings)} checked={false} recommended={false} onToggle={() => undefined} />,
  );
  expect(container.textContent).toContain('证据待核 · 1 条');
  const hinted = container.querySelector('[title*="证据待核"]');
  expect(hinted?.getAttribute('title')).toContain('弼马温');
});

it('没有证据警告时不渲染标记行', () => {
  const { container } = render(
    <PlanCard plan={plan([])} checked={false} recommended={false} onToggle={() => undefined} />,
  );
  expect(container.textContent).not.toContain('证据待核');
});
