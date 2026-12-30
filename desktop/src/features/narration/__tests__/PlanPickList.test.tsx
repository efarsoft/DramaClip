// @vitest-environment jsdom
/**
 * 方案卡勾选 → 出片提交的是这批的 id；换批之后旧勾选必须作废。
 * 规划一次、出片一次之间隔着一次「再生成」，方案 id 是按批次新建的。
 * 上一批的勾选如果留着，`export.submit` 就会收到本批根本不存在的 id。
 * 另钉（卷三图4 / 意见08 / 静默清单第2条）：覆盖度行常驻、成本预估一期口径。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { PlanPickList } from '../PlanPickList';

/** jsdom 缺 ResizeObserver（antd Modal 浮层要用）：环境假象，不是被测判据。 */
beforeAll(() => {
  class NoResizeObserver {
    observe(): void {
      // 尺寸变化由真浏览器管
    }
    unobserve(): void {
      // 同上
    }
    disconnect(): void {
      // 同上
    }
  }
  globalThis.ResizeObserver = NoResizeObserver;
});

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
  autoReport: null,
  clearAutoReport: vi.fn(),
  run: vi.fn(),
  runQuick: vi.fn(() => Promise.resolve(true)),
  runAutoBatch: vi.fn(() => Promise.resolve(true)),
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
    <PlanPickList batch={{ ...idleBatch, plans }} queue={queue} projectId="proj" episodeCount={episodeCount} avgBytes={avgBytes} />,
  );
}

it('默认每模式预选 2 条推荐，直接出片不用盲选', () => {
  const run = vi.fn();
  pickList([plan('a'), plan('b')], { ...idleQueue, run });
  fireEvent.click(screen.getByRole('button', { name: /生成成片/ }));
  expect(run).toHaveBeenCalledWith(['a', 'b']);
  expect(screen.getAllByText('推荐')).toHaveLength(2);
});

it('点击卡片主体只查看详情，勾选框才取消选择', () => {
  const run = vi.fn();
  pickList([plan('a'), plan('b')], { ...idleQueue, run });

  // 角度标签属于卡片主体：浏览详情时不能顺手改变出片选择。
  fireEvent.click(screen.getByText('角度 a'));
  expect(screen.getByText('已选 2 / 2 条方案')).not.toBeNull();

  fireEvent.click(screen.getByRole('checkbox', { name: '取消选择方案：角度 a' }));
  expect(screen.getByText('已选 1 / 2 条方案')).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /生成成片/ }));
  expect(run).toHaveBeenCalledWith(['b']);
});

it('方案卡标题是原生详情按钮，勾选框有可访问名称', () => {
  pickList([plan('a'), plan('b')]);
  const details = screen.getByRole('button', { name: '在右侧详情栏展示：角度 a' });
  expect(details.tagName).toBe('BUTTON');

  const toggle = screen.getByRole('checkbox', { name: '取消选择方案：角度 a' });
  expect(toggle.tagName).toBe('INPUT');
  fireEvent.click(toggle);
  expect(screen.getByText('已选 1 / 2 条方案')).not.toBeNull();
  expect(screen.getByRole('checkbox', { name: '选择方案：角度 a' })).toBeTruthy();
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
  expect(screen.getByRole('button', { name: /生成成片/ }).hasAttribute('disabled')).toBe(false);
});

it('focusPlanId 指向未默认推荐的方案时，中栏聚焦到它但不替用户勾选', async () => {
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [plan('a'), plan('b'), plan('c')] }}
      queue={idleQueue}
      episodeCount={2}
      avgBytes={null}
      focusPlanId="c"
    />,
  );
  // 同模式每模式默认只推荐前 2 条；c 未被勾选，聚焦后中栏主动作应是「加入选择」。
  expect(await screen.findByRole('button', { name: /加\s*入\s*选\s*择/ })).toBeTruthy();
  expect(screen.getByText('已选 2 / 3 条方案')).toBeTruthy();
});

it('可回审查的拒绝项给「查看方案」并回传 plan_id；音色类不造假定位入口', () => {
  const onLocatePlan = vi.fn();
  const rejectedQueue = {
    ...idleQueue,
    rejected: [
      { plan_id: 'a', reason: '有 1 段旁白缺文案', reason_code: 'missing_copy' },
      { plan_id: 'b', reason: '无法自动提取参考音色', reason_code: 'voice_unavailable' },
    ],
  };
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [plan('a'), plan('b')] }}
      queue={rejectedQueue}
      episodeCount={2}
      avgBytes={null}
      onLocatePlan={onLocatePlan}
    />,
  );

  // 只有缺文案这一条可定位：getByRole 在出现多个时会直接报错，等同于唯一性断言。
  const locateButton = screen.getByRole('button', { name: /查\s*看\s*方\s*案/ });
  fireEvent.click(locateButton);
  expect(onLocatePlan).toHaveBeenCalledWith('a');
  expect(screen.getByText(/缺文案/)).toBeTruthy();
  // 音色问题不在审查卡内可修：原因原文保留，但不出现第二个定位按钮。
  expect(screen.getByText(/无法自动提取参考音色/)).toBeTruthy();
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
  expect(screen.getByRole('button', { name: /生成成片/ }).hasAttribute('disabled')).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: /^重\s*掷$/ }));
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
  fireEvent.click(screen.getByRole('button', { name: /生成成片/ }));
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
  fireEvent.click(screen.getByRole('checkbox', { name: '取消选择方案：角度 a' }));
  expect(screen.getByText('1 条')).toBeTruthy(); // 手动清掉一条：条数照实
  // 清到一条后磁盘仍有口径：耗时与 LLM 成稿保持「—」双芯片
  expect(screen.getAllByText('—')).toHaveLength(2);
});

it('没有已完成成片：磁盘项显示「—」而不是编一个系数', () => {
  pickList([plan('a')], idleQueue, 2, null);
  expect(screen.getByText('1 条')).toBeTruthy();
  expect(screen.queryByText(/GB（估）/)).toBeNull();
});

it('审查中栏展示当前方案的旁白分段和取材窗口', () => {
  const detail: NarrationPlan = {
    ...plan('detail', ['e1']),
    plan_data: {
      mode: 'cross_narration',
      timeline: [{ episode_id: 'e1', start: 0, end: 10, audio: 'original' }],
      narration_texts: [{ id: 'n0', text: '这是中栏完整旁白。' }],
    },
  };
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [detail] }}
      queue={idleQueue}
      episodeCount={1}
      avgBytes={null}
      episodeCovers={{ e1: { cover: null, number: 1 } }}
    />,
  );

  expect(screen.getByText('旁白 01')).toBeTruthy();
  expect(screen.getByText('EP01 00:00–00:10')).toBeTruthy();
  expect(screen.getByText('10s')).toBeTruthy();
});

describe('审查台：全选 / 分组 / 快捷选择', () => {
  it('全选框三态：默认推荐为半选，点一次选满并按序提交，再点清空', () => {
    const run = vi.fn();
    pickList([plan('a'), plan('b'), plan('c')], { ...idleQueue, run });

    const all = screen.getByRole('checkbox', { name: '全选可生成方案' });
    // antd 半选态挂在 .ant-checkbox-indeterminate（jsdom 不计算 input.indeterminate 视觉）。
    expect(all.closest('label')?.querySelector('.ant-checkbox-indeterminate')).toBeTruthy();

    fireEvent.click(all);
    expect(screen.getByText('已选 3 / 可生成 3')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /生成成片/ }));
    expect(run).toHaveBeenLastCalledWith(['a', 'b', 'c']);

    fireEvent.click(all);
    expect(screen.getByText('已选 0 / 可生成 3')).toBeTruthy();
  });

  it('按解说模式分组，组级勾选只影响本组', () => {
    const full: NarrationPlan = { ...plan('f1'), narration_mode: 'full_narration' };
    pickList([plan('c1'), full]);

    const crossGroup = screen.getByRole('checkbox', { name: '全选交叉解说分组' });
    expect(screen.getByRole('checkbox', { name: '全选全片解说分组' })).toBeTruthy();
    // 模式名同时出现在分组头与右栏已选模式，至少各有一处分组标题。
    expect(screen.getAllByText('交叉解说').length).toBeGreaterThan(0);
    expect(screen.getAllByText('全片解说').length).toBeGreaterThan(0);

    // 两组各一条，默认都被推荐选中；取消交叉组后只剩全片组。
    fireEvent.click(crossGroup);
    expect(screen.getByText('已选 1 / 可生成 2')).toBeTruthy();
  });

  it('只选体检通过：把带 copy 结论的方案从选择中剔除，提交只剩干净条', () => {
    const run = vi.fn();
    const dirty: NarrationPlan = {
      ...plan('dirty'),
      defects: [
        {
          target: 'copy',
          rule_id: 'COPY_SENTENCE_LENGTH',
          layer: 'copy',
          severity: 'soft',
          location: 'n0',
          message: '有句一口气念不完的槽位',
          fix_hint: '',
          needs_human: true,
        },
      ],
    };
    pickList([dirty, plan('clean')], { ...idleQueue, run });

    fireEvent.click(screen.getByRole('button', { name: '只选通过' }));
    expect(screen.getByText('已选 1 / 可生成 2')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /生成成片/ }));
    expect(run).toHaveBeenLastCalledWith(['clean']);
  });

  it('清空快捷动作把选择归零并禁用生成', () => {
    pickList([plan('a'), plan('b')]);
    fireEvent.click(screen.getByRole('button', { name: '清空' }));
    expect(screen.getByText('已选 0 / 可生成 2')).toBeTruthy();
    expect(screen.getByRole('button', { name: /生成成片/ }).hasAttribute('disabled')).toBe(true);
  });

  it('中栏详情的选择按钮与左栏勾选同源：取消后计数减少，清空后可重新加入', () => {
    pickList([plan('a'), plan('b')]);
    // 取消当前详情方案后，详情按既有回退逻辑跳到下一条仍选中的方案。
    fireEvent.click(screen.getByRole('button', { name: '取消选择' }));
    expect(screen.getByText('已选 1 / 2 条方案')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '取消选择' }));
    expect(screen.getByText('已选 0 / 2 条方案')).toBeTruthy();
    // 没有选中项后详情回到首条（未选），出现“加入选择”，点击可恢复。
    fireEvent.click(screen.getByRole('button', { name: '加入选择' }));
    expect(screen.getByText('已选 1 / 2 条方案')).toBeTruthy();
  });
});

describe('空态与整批不可生成的主出口', () => {
  it('还没有方案时给「去规划生成」按钮并回传导航回调', () => {
    const onGoPlanning = vi.fn();
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [] }}
        queue={idleQueue}
        projectId="proj"
        episodeCount={2}
        avgBytes={null}
        onGoPlanning={onGoPlanning}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '去规划生成' }));
    expect(onGoPlanning).toHaveBeenCalledTimes(1);
  });

  it('方案正在产出时，空态按钮改为查看生成进度', () => {
    render(
      <PlanPickList
        batch={{ ...idleBatch, planning: true, plans: [] }}
        queue={idleQueue}
        projectId="proj"
        episodeCount={2}
        avgBytes={null}
        onGoPlanning={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: '查看生成进度' })).toBeTruthy();
  });

  it('整批都过不了门禁时，不再误提示「先勾选」，给原因说明与回规划出口', () => {
    const onGoPlanning = vi.fn();
    const blocked: NarrationPlan = {
      ...plan('blocked'),
      status: 'draft',
      block_reason: '收尾没有指向看全集',
    };
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [blocked] }}
        queue={idleQueue}
        projectId="proj"
        episodeCount={2}
        avgBytes={null}
        onGoPlanning={onGoPlanning}
      />,
    );

    expect(screen.getByText(/都还不能生成/)).toBeTruthy();
    expect(screen.queryByText('先勾选至少一条方案')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '回规划生成' }));
    expect(onGoPlanning).toHaveBeenCalledTimes(1);
  });

  it('仍有可生成方案、只是用户清空勾选时，保留「先勾选」提示而非门禁文案', () => {
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [plan('a')] }}
        queue={idleQueue}
        projectId="proj"
        episodeCount={2}
        avgBytes={null}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '清空' }));
    expect(screen.getByText('先勾选至少一条方案')).toBeTruthy();
    expect(screen.queryByText(/都还不能生成/)).toBeNull();
  });
});

describe('质量门与强制导出', () => {
  it('质量未达标方案不可勾选，但可从详情确认强制导出并带原因提交', async () => {
    const run = vi.fn(() => Promise.resolve(true));
    const held: NarrationPlan = {
      ...plan('held'),
      status: 'needs_review',
      defects: [
        {
          target: 'quality',
          rule_id: 'quality_hook_failed',
          reason_code: 'quality_hook_failed',
          layer: 'quality',
          severity: 'hard',
          dimension: 'Q1',
          quality_level: 'L1',
          message: '开场是问候/自介，前 3 秒留不住人',
          fix_hint: '第一句直接抛冲突',
          location: 'timeline[0]',
          evidence: ['hook_power=5'],
        },
      ],
    };
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [held] }}
        queue={{ ...idleQueue, run }}
        projectId="proj"
        episodeCount={2}
        avgBytes={null}
      />,
    );

    expect(screen.getAllByText(/质量未达标/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/开场钩子不足/).length).toBeGreaterThan(0);
    expect(screen.getByText('改法：第一句直接抛冲突')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '强制导出（已确认）' }));
    fireEvent.change(screen.getByPlaceholderText(/放行原因/), { target: { value: '人工确认' } });
    fireEvent.click(await screen.findByRole('button', { name: '确认强制导出' }));
    await waitFor(() => {
      expect(run).toHaveBeenCalledWith(['held'], {
        forceQualityHold: true,
        overrideReason: '人工确认',
      });
    });
  });

  it('quality_hold 拒绝项可回审查定位', () => {
    const onLocatePlan = vi.fn();
    const rejectedQueue = {
      ...idleQueue,
      rejected: [
        { plan_id: 'a', reason: '方案质量未达标，需人工确认强制导出', reason_code: 'quality_hold' },
      ],
    };
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [plan('a')] }}
        queue={rejectedQueue}
        episodeCount={2}
        avgBytes={null}
        onLocatePlan={onLocatePlan}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /查\s*看\s*方\s*案/ }));
    expect(onLocatePlan).toHaveBeenCalledWith('a');
  });
});
