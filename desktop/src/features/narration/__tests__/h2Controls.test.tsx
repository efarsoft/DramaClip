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
  autoReport: null,
  clearAutoReport: vi.fn(),
  run: vi.fn(() => Promise.resolve(true)),
  runQuick: vi.fn(() => Promise.resolve(true)),
  runAutoBatch: vi.fn(() => Promise.resolve(true)),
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
        onChangePromoTasks={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
      />,
    );
    expect(screen.getByRole('button', { name: /生成方案/ }).hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('先勾选至少一个模板')).toBeTruthy();
  });

  it('ModePicker：勾了模式 → 前置条件提示退场，按钮可用', () => {
    render(
      <ModePicker
        batch={idleBatch}
        modes={['full_narration']}
        k={3}
        promoTasks={['pull_new']}
        onChangePromoTasks={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
      />,
    );
    expect(screen.queryByText('先勾选至少一个模板')).toBeNull();
    expect(screen.getByRole('button', { name: /生成方案/ }).hasAttribute('disabled')).toBe(false);
  });
});

describe('选模式底栏：交付形态单选与条数公式', () => {
  afterEach(cleanup);

  const renderPicker = (overrides: Partial<Parameters<typeof ModePicker>[0]> = {}): void => {
    render(
      <ModePicker
        batch={idleBatch}
        modes={['full_narration']}
        k={3}
        promoTasks={['pull_new']}
        onChangePromoTasks={() => undefined}
        onGenerate={() => undefined}
        onToggleMode={() => undefined}
        onSelectAll={() => undefined}
        onKChange={() => undefined}
        {...overrides}
      />,
    );
  };

  it('ModePicker：三个形态可见、默认单选，当前形态的说明常显在底栏下一行', () => {
    renderPicker();
    const goalLabel = screen.getByText('形态');
    expect(goalLabel.getAttribute('title')).toContain('不锁时长');
    expect(screen.getByText('✓ 投流切片')).toBeTruthy();
    expect(screen.getByText('结尾钩子片')).toBeTruthy();
    expect(screen.getByText('二创回顾')).toBeTruthy();
    // 说明不再只挂在 title 上：常显一行，用户一眼知道这个形态要交什么
    expect(screen.getByText('只打一个最强冲突，结尾停在证据')).toBeTruthy();
    expect(screen.queryByText('60 秒')).toBeNull();
    expect(screen.queryByText('3–5 分钟')).toBeNull();
    expect(screen.queryByText('合集')).toBeNull();
  });

  it('ModePicker：点另一种形态 → 单选替换，只报这一个目标', () => {
    const onChangePromoTasks = vi.fn();
    renderPicker({ promoTasks: ['pull_new'], onChangePromoTasks });
    fireEvent.click(screen.getByText('二创回顾'));
    expect(onChangePromoTasks).toHaveBeenCalledWith(['retain']);
  });

  it('ModePicker：勾「每种各出一版」→ 三种全选；取消勾选 → 回到当前单选', () => {
    const onChangePromoTasks = vi.fn();
    renderPicker({ k: 2, promoTasks: ['pull_new'], onChangePromoTasks });
    fireEvent.click(screen.getByRole('checkbox', { name: /每种各出一版/ }));
    expect(onChangePromoTasks).toHaveBeenCalledWith(['pull_new', 'follow_next', 'retain']);
    cleanup();

    const onBack = vi.fn();
    renderPicker({ k: 2, promoTasks: ['follow_next', 'pull_new', 'retain'], onChangePromoTasks: onBack });
    // 3 种形态 × 每形态 2 条 × 1 个模式 = 共 6 条
    expect(screen.getByText('共 6 条')).toBeTruthy();
    fireEvent.click(screen.getByRole('checkbox', { name: /每种各出一版/ }));
    expect(onBack).toHaveBeenCalledWith(['follow_next']);
  });

  it('ModePicker：只选长剧情 → 不摆形态芯片，灰字说明不按形态倍增、下拉标签改「每条」', () => {
    const onChangePromoTasks = vi.fn();
    renderPicker({ modes: ['long_story'], k: 1, onChangePromoTasks });
    expect(screen.queryByText('✓ 投流切片')).toBeNull();
    expect(screen.queryByRole('checkbox', { name: /每种各出一版/ })).toBeNull();
    expect(
      screen.getByText('长剧情按连续三集窗口出片，换「每条」就是换几段不同的三集，不按交付形态倍增'),
    ).toBeTruthy();
    expect(screen.getByText('每条')).toBeTruthy();
    expect(screen.getByText('共 1 条')).toBeTruthy();
  });

  it('ModePicker：纯原片剪辑接回形态轴 → 渲染芯片、按形态倍增条数（不再灰字豁免）', () => {
    renderPicker({ modes: ['raw_clip'], k: 1, promoTasks: ['pull_new', 'retain'] });
    expect(screen.getByText('✓ 投流切片')).toBeTruthy();
    expect(screen.getByText('结尾钩子片')).toBeTruthy();
    expect(screen.getByText('✓ 二创回顾')).toBeTruthy();
    expect(screen.getByRole('checkbox', { name: /每种各出一版/ })).toBeTruthy();
    expect(screen.getByText('每个形态')).toBeTruthy();
    expect(screen.getByText('共 2 条')).toBeTruthy();
    expect(screen.queryByText(/长剧情按连续三集窗口出片/)).toBeNull();
  });

  it('ModePicker：混合选择 → 写明条数公式；只有长剧情被豁免时不随形态倍增', () => {
    renderPicker({
      modes: ['raw_clip', 'long_story', 'cross_narration'],
      k: 1,
      promoTasks: ['pull_new', 'retain'],
    });
    expect(screen.getByText('共 5 条')).toBeTruthy();
    // 逐模式明细收进 title，不再在底栏铺一长串；可见的只留「N 种模式」。
    expect(screen.getByText('共 5 条').getAttribute('title')).toContain(
      '（纯原片剪辑 2 + 长剧情 1 + 交叉解说 2）',
    );
    expect(screen.getByText('· 3 种模板')).toBeTruthy();
    expect(screen.getByText(/长剧情按连续三集窗口出片，不按交付形态倍增/)).toBeTruthy();
    expect(screen.queryByText(/纯原片、长剧情按素材出片/)).toBeNull();
  });

  it('ModePicker：全选只负责勾满模式，不再偷改条数', () => {
    const onSelectAll = vi.fn();
    const onKChange = vi.fn();
    renderPicker({ k: 1, onSelectAll, onKChange });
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
    // 默认每模式勾 2 条（不用盲选）；三栏审查页里中栏是详情，勾选操作走左栏勾选框。
    fireEvent.click(await screen.findByRole('checkbox', { name: '取消选择方案：角度 p1' }));
    fireEvent.click(screen.getByRole('checkbox', { name: '取消选择方案：角度 p2' }));
    expect(await screen.findByText('已选 0 / 2 条方案')).toBeTruthy();
    expect(screen.getByRole('button', { name: /生成成片/ }).hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('先勾选至少一条方案')).toBeTruthy();
  });
});

describe('规划页不暴露单次证据覆盖控件', () => {
  it('选模式底栏与左栏都不再出现证据/审查规则档位选择，统一走设置页', () => {
    const picker = readFileSync('src/features/narration/ModePicker.tsx', 'utf-8');
    expect(picker).not.toContain('证据档位');
    expect(picker).not.toContain('PlanEvidenceMode');
    expect(picker).not.toContain('EVIDENCE_');
    const page = readFileSync('src/features/narration/ProductionPage.tsx', 'utf-8');
    expect(page).not.toContain('PlanReviewRulesSection');
    expect(page).not.toContain('evidenceMode');
  });
});