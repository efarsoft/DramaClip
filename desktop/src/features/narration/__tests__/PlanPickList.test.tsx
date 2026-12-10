// @vitest-environment jsdom
/**
 * 方案卡勾选 → 出片提交的是这批的 id；换批之后旧勾选必须作废。
 * 规划一次、出片一次之间隔着一次「再生成」，方案 id 是按批次新建的。
 * 上一批的勾选如果留着，`export.submit` 就会收到本批根本不存在的 id。
 * 另钉（卷三图4 / 意见08 / 静默清单第2条）：覆盖度行常驻、成本预估一期口径。
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { PlanPickList } from '../PlanPickList';

afterEach(() => {
  cleanup();
});

function plan(id: string, episodeIds: string[] = ['e1']): NarrationPlan {
  return {
    id,
    project_id: 'proj',
    narration_mode: 'cross_narration',
    episode_ids: episodeIds,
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

const idleQueue = {
  submitting: false,
  rejected: [],
  error: '',
  run: vi.fn(),
    rerollOne: vi.fn(() => Promise.resolve()),
};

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

function pickList(plans: NarrationPlan[], queue = idleQueue, episodeCount = 2, avgBytes: number | null = null) {
  return render(
    <PlanPickList batch={{ ...idleBatch, plans }} queue={queue} episodeCount={episodeCount} avgBytes={avgBytes} />,
  );
}

it('默认每模式预选 2 条推荐，直接出片不用盲选', () => {
  const run = vi.fn();
  pickList([plan('a'), plan('b')], { ...idleQueue, run });
  fireEvent.click(screen.getByRole('button', { name: /开始出片/ }));
  expect(run).toHaveBeenCalledWith(['a', 'b']);
  expect(screen.getAllByText('推荐')).toHaveLength(2);
});

it('取消一条推荐后，另一条保持勾选', () => {
  const run = vi.fn();
  pickList([plan('a'), plan('b')], { ...idleQueue, run });
  fireEvent.click(screen.getByText('角度 a')); // 取消 a
  expect(screen.getByText('已选 1 / 2 条方案')).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /开始出片/ }));
  expect(run).toHaveBeenCalledWith(['b']);
});

it('方案卡主标签是原生按钮：键盘用户不走整卡 onClick 也能取消', () => {
  pickList([plan('a'), plan('b')]);
  const toggle = screen.getByRole('button', { name: '取消选择方案：角度 a' });
  expect(toggle.tagName).toBe('BUTTON');
  fireEvent.click(toggle);
  expect(screen.getByText('已选 1 / 2 条方案')).not.toBeNull();
  expect(screen.getByRole('button', { name: '选择方案：角度 a' })).toBeTruthy();
});

it('换了批次，勾选按新批次的默认推荐重置', () => {
  const { rerender } = render(
    <PlanPickList batch={{ ...idleBatch, plans: [plan('a')] }} queue={idleQueue} episodeCount={2} avgBytes={null} />,
  );
  expect(screen.getByText('已选 1 / 1 条方案')).not.toBeNull();

  rerender(
    <PlanPickList batch={{ ...idleBatch, plans: [plan('c'), plan('d')] }} queue={idleQueue} episodeCount={2} avgBytes={null} />,
  );
  expect(screen.getByText('已选 2 / 2 条方案')).not.toBeNull();
  expect(screen.getByRole('button', { name: /开始出片/ }).hasAttribute('disabled')).toBe(false);
});

it('剧本清洗丢了几段就写在卡上：不说出口，方案看起来像天生只有这么长', () => {
  const dropped: NarrationPlan = {
    ...plan('a'),
    plan_data: { ...plan('a').plan_data, dropped_segments: 3 },
  };
  pickList([dropped, plan('b')]);
  expect(screen.getByText('剧本丢弃 3 段')).not.toBeNull();
  expect(screen.getAllByText(/剧本丢弃/)).toHaveLength(1);
});

it('没有角度名的方案也照样显示任务与母题徽标', () => {
  const noAngle: NarrationPlan = {
    ...plan('a'),
    angle: '',
    plan_data: { ...plan('a').plan_data, arc: 'glory_first', promo_task: 'pull_new' },
  };
  pickList([noAngle]);
  expect(screen.getByText('先扬后揭')).not.toBeNull();
  expect(screen.getByText('投流切片')).not.toBeNull();
});

it('坏方案明确不可渲染，不能预选，但可重掷', () => {
  const rerollOne = vi.fn(() => Promise.resolve());
  const broken: NarrationPlan = {
    ...plan('broken'),
    plan_data: {} as NarrationPlan['plan_data'],
    status: 'ready',
    block_reason: '方案数据损坏',
  };
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [broken], rerollOne }}
      queue={idleQueue}
      episodeCount={2}
      avgBytes={null}
    />,
  );

  expect(screen.getByText('方案数据损坏')).not.toBeNull();
  expect(screen.getByText('已选 0 / 1 条方案')).not.toBeNull();
  expect(screen.getByRole('button', { name: /开始出片/ }).hasAttribute('disabled')).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: /重\s*掷/ }));
  expect(rerollOne).toHaveBeenCalledWith(broken);
});

it('过不了转化门禁的方案不能勾选出片', () => {
  const run = vi.fn();
  const blocked: NarrationPlan = {
    ...plan('a'),
    status: 'draft',
    block_reason: '收尾没有指向看全集',
  };
  pickList([blocked, plan('b')], { ...idleQueue, run });
  fireEvent.click(screen.getByRole('button', { name: /开始出片/ }));
  expect(run).toHaveBeenCalledWith(['b']);
  expect(screen.getByText('收尾没有指向看全集')).not.toBeNull();
});

it('覆盖度行常驻卡头：取材集去重 n / 全剧 m', () => {
  pickList([plan('a', ['e1', 'e2']), plan('b', ['e2'])], idleQueue, 3);
  expect(screen.getByText(/本次规划覆盖/)).toBeTruthy();
  expect(screen.getByText('2/3')).toBeTruthy();
});

it('底栏合计体检：几条通过、几条要改，只重掷要改的那几条', () => {
  const rerollMany = vi.fn(() => Promise.resolve());
  // 判据只有服务端一份：有 copy 层结论就是「要改」，没有就是「通过」。
  // 前端不再按文案字面自己判（那样会和服务端长成两套尺子）。
  const dirty: NarrationPlan = {
    ...plan('dirty', ['e1']),
    plan_data: {
      mode: 'cross_narration',
      timeline: [],
      narration_texts: [{ id: 'n0', text: '他摔了门就走。这一去就是3年。' }],
    },
    defects: [
      {
        target: 'copy',
        rule_id: 'COPY_SENTENCE_LENGTH',
        layer: 'copy',
        severity: 'soft',
        location: 'n0',
        message: '有句一口气念不完（超 25 字）的槽位：n0',
        fix_hint: '',
        needs_human: true,
      },
    ],
  };
  // 干净的那条：服务端没有 copy 层结论
  const clean: NarrationPlan = {
    ...plan('clean', ['e1']),
    plan_data: {
      mode: 'cross_narration',
      timeline: [],
      narration_texts: [{ id: 'n0', text: '他摔了门就走。点击左下角看全集。' }],
    },
    defects: [],
  };
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [dirty, clean], rerollMany }}
      queue={idleQueue}
      episodeCount={2}
      avgBytes={null}
    />,
  );
  expect(screen.getByText(/文案体检 1 条通过 · 1 条要改/)).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /只重掷这 1 条/ }));
  expect(rerollMany).toHaveBeenCalledWith([dirty]);
});

it('集数拿不到时覆盖度行缺席，不拿 0/0 充数', () => {
  pickList([plan('a')], idleQueue, 0);
  expect(screen.queryByText(/本次规划覆盖/)).toBeNull();
});

it('成本预估一期口径：条数照实、磁盘带「估」字、耗时与 LLM 就是「—」', () => {
  pickList([plan('a'), plan('b')], idleQueue, 2, 1073741824);
  expect(screen.getByText('成本预估')).toBeTruthy();
  expect(screen.getByText('2 条')).toBeTruthy(); // 默认预选每模式 2 条
  expect(screen.getByText('约 2.0 GB（估）')).toBeTruthy();
  fireEvent.click(screen.getByText('角度 a'));
  expect(screen.getByText('1 条')).toBeTruthy(); // 手动清掉一条：条数照实
  // 清到一条后磁盘仍有口径：耗时与 LLM 成稿保持「—」双芯片
  expect(screen.getAllByText('—')).toHaveLength(2);
});

it('没有已完成成片：磁盘项显示「—」而不是编一个系数', () => {
  pickList([plan('a')], idleQueue, 2, null);
  expect(screen.getByText('1 条')).toBeTruthy();
  expect(screen.queryByText(/GB（估）/)).toBeNull();
});
