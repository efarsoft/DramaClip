// @vitest-environment jsdom
/** H2 §2.5/§2.6：禁用要有可见前置条件；死组件不留「以后可能用」。
 *
 * 死 Modal 的判据只能落在源码上：`open={false}` 的 antd Modal 一个节点都不渲染，
 * 界面观测不到它存在——而它每次渲染方案卡都在挂载、解析 8 段文案。
 */
import { readFileSync } from 'node:fs';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { ModePicker } from '../ModePicker';
import { PlanPickList } from '../PlanPickList';
import type { PlanBatch } from '../usePlanBatch';
import type { ExportQueue } from '../useExportQueue';

/** 签名要 Promise<void>，但用例不真的 await 空实现——写成 async 会被 require-await 判红。 */
const resolved = (): Promise<void> => Promise.resolve();

const idleBatch: PlanBatch = {
  planning: false,
  percent: 0,
  stageText: '',
  plans: [],
  error: '',
  failDetail: '',
  batchId: null,
  spec: null,
  run: vi.fn(resolved),
  rerollOne: vi.fn(resolved),
  rerollMany: vi.fn(resolved),
  cancel: vi.fn(resolved),
};

const idleQueue: ExportQueue = {
  submitting: false,
  rejected: [],
  error: '',
  run: vi.fn(() => Promise.resolve(true)),
};

/** 一条最小方案：文案只有一句拐点钩子，够 PlanPickList 画出勾选行。 */
function plan(id: string): NarrationPlan {
  return {
    id,
    project_id: 'proj',
    narration_mode: 'cross_narration',
    episode_ids: ['e1'],
    plan_data: {
      mode: 'cross_narration',
      timeline: [],
      narration_texts: [{ id: 'n0', text: `第 ${id} 条的钩子。` }],
    },
    status: 'ready',
    created_at: 0,
    angle: `角度 ${id}`,
  };
}

describe('PlanCard 死 Modal 实例', () => {
  it('只留 PlanCopyButton 那一处 Modal：`copyOpen` 与它的常驻实例一并删除', () => {
    const source = readFileSync('src/features/narration/PlanCard.tsx', 'utf-8');
    expect(source).not.toMatch(/copyOpen/);
    const instances = source.match(/<PlanCopyModal\b/g) ?? [];
    expect(instances).toHaveLength(1);
  });
});

describe('禁用按钮的可见前置条件', () => {
  afterEach(cleanup);

  it('ModePicker：一个模式都没勾 → 生成方案禁用并说明缺什么', () => {
    render(
      <ModePicker
        batch={idleBatch}
        modes={[]}
        k={3}
        promoTasks={['pull_new']}
        onTogglePromoTask={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
        evidenceMode=""
        onEvidenceModeChange={() => undefined}
      />,
    );
    expect(screen.getByRole('button', { name: /生成方案/ }).hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('先勾选至少一个模式')).toBeTruthy();
  });

  it('ModePicker：勾了模式 → 前置条件提示退场，按钮可用', () => {
    render(
      <ModePicker
        batch={idleBatch}
        modes={['full_narration']}
        k={3}
        promoTasks={['pull_new']}
        onTogglePromoTask={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
        evidenceMode=""
        onEvidenceModeChange={() => undefined}
      />,
    );
    expect(screen.queryByText('先勾选至少一个模式')).toBeNull();
    expect(screen.getByRole('button', { name: /生成方案/ }).hasAttribute('disabled')).toBe(false);
  });
});

describe('选模式底栏：目标多选与条数', () => {
  afterEach(cleanup);

  it('ModePicker：形态三个芯片可见、可多选，不摆时长档', () => {
    render(
      <ModePicker
        batch={idleBatch}
        modes={['full_narration']}
        k={3}
        promoTasks={['pull_new']}
        onTogglePromoTask={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
        evidenceMode=""
        onEvidenceModeChange={() => undefined}
      />,
    );
    // 目标收进底栏且不再是下拉：三个口径都是可见芯片，范围说明挂在「目标」title 上
    const goalLabel = screen.getByText('形态');
    expect(goalLabel.getAttribute('title')).toContain('不锁时长');
    expect(screen.getByText(/投流切片/)).toBeTruthy();
    expect(screen.getByText(/结尾钩子片/)).toBeTruthy();
    expect(screen.getByText(/二创回顾/)).toBeTruthy();
    expect(document.querySelector('.ant-select-selection-item[title="投流切片"]')).toBeNull();
    expect(screen.queryByText('60 秒')).toBeNull();
    expect(screen.queryByText('3–5 分钟')).toBeNull();
    expect(screen.queryByText('合集')).toBeNull();
  });

  it('ModePicker：点多一种形态 → 只报这一个目标（多选由页面状态合并）', () => {
    const onTogglePromoTask = vi.fn();
    render(
      <ModePicker
        batch={idleBatch}
        modes={['full_narration']}
        k={2}
        promoTasks={['pull_new', 'follow_next']}
        onTogglePromoTask={onTogglePromoTask}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
        evidenceMode=""
        onEvidenceModeChange={() => undefined}
      />,
    );
    fireEvent.click(screen.getByText('二创回顾'));
    expect(onTogglePromoTask).toHaveBeenCalledWith('retain');
    // 2 种形态 × 每形态 2 条 × 1 个模式 = 共 4 条
    expect(screen.getByText('共 4 条')).toBeTruthy();
  });

  it('ModePicker：全选只负责勾满模式与目标，不再偷改条数', () => {
    const onSelectAll = vi.fn();
    const onKChange = vi.fn();
    render(
      <ModePicker
        batch={idleBatch}
        modes={['full_narration']}
        k={1}
        promoTasks={['pull_new']}
        onTogglePromoTask={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={onSelectAll}
        onKChange={onKChange}
        evidenceMode=""
        onEvidenceModeChange={() => undefined}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /全\s*选/ }));
    expect(onSelectAll).toHaveBeenCalledTimes(1);
    expect(onKChange).not.toHaveBeenCalled();
  });

  it('PlanPickList：把默认推荐全部取消 → 开始出片禁用并说明缺什么', async () => {
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [plan('p1'), plan('p2')] }}
        queue={idleQueue}
        episodeCount={2}
        avgBytes={null}
      />,
    );
    // 默认每模式勾 2 条（不用盲选）；三栏审查页里中栏是详情，勾选操作走左栏方案卡。
    fireEvent.click(await screen.findByRole('button', { name: '取消选择方案：角度 p1' }));
    fireEvent.click(screen.getByRole('button', { name: '取消选择方案：角度 p2' }));
    expect(await screen.findByText('已选 0 / 2 条方案')).toBeTruthy();
    expect(screen.getByRole('button', { name: /生成成片/ }).hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('先勾选至少一条方案')).toBeTruthy();
  });
});