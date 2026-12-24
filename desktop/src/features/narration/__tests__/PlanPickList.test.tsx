// @vitest-environment jsdom
/**
 * 方案卡勾选 → 出片提交的是这批的 id；换批之后旧勾选必须作废。
 * 规划一次、出片一次之间隔着一次「再生成」，方案 id 是按批次新建的。
 * 上一批的勾选如果留着，`export.submit` 就会收到本批根本不存在的 id。
 * 另钉（卷三图4 / 意见08 / 静默清单第2条）：覆盖度行常驻、成本预估一期口径。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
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

it('一键出样片不读勾选：带 projectId 与全部可出候选调用，成功后触发跳转', async () => {
  const runQuick = vi.fn(() => Promise.resolve(true));
  const onExportSubmitted = vi.fn();
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [plan('a'), plan('b')] }}
      queue={{ ...idleQueue, runQuick }}
      projectId="proj-1"
      episodeCount={2}
      avgBytes={null}
      onExportSubmitted={onExportSubmitted}
    />,
  );
  // 取消默认勾选的 a：一键候选来自可出方案而非勾选集合。
  fireEvent.click(screen.getByText('角度 a'));
  fireEvent.click(screen.getByRole('button', { name: /批量与样片/ }));
  fireEvent.click(screen.getByRole('button', { name: /一键出样片/ }));
  expect(runQuick).toHaveBeenCalledWith('proj-1', ['a', 'b']);
  await waitFor(() => { expect(onExportSubmitted).toHaveBeenCalledTimes(1); });
});

it('没有过门禁的方案时，一键按钮禁用', () => {
  const blocked: NarrationPlan = { ...plan('x'), block_reason: '方案数据损坏' };
  render(
    <PlanPickList
      batch={{ ...idleBatch, plans: [blocked] }}
      queue={idleQueue}
      projectId="proj-1"
      episodeCount={1}
      avgBytes={null}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: /批量与样片/ }));
  expect(screen.getByRole('button', { name: /一键出样片/ }).hasAttribute('disabled')).toBe(true);
});

it('取消一条推荐后，另一条保持勾选', () => {
  const run = vi.fn();
  pickList([plan('a'), plan('b')], { ...idleQueue, run });
  fireEvent.click(screen.getByText('角度 a')); // 取消 a
  expect(screen.getByText('已选 1 / 2 条方案')).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /生成成片/ }));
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

describe('自动批量导出', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });
  afterEach(() => {
    window.localStorage.clear();
  });

  it('首次点击先轻量授权：确认后按默认上限调用并记住本项目选择', async () => {
    const runAutoBatch = vi.fn(() => Promise.resolve(true));
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [plan('a'), plan('b')] }}
        queue={{ ...idleQueue, runAutoBatch }}
        projectId="proj-1"
        episodeCount={2}
        avgBytes={null}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /批量与样片/ }));
    fireEvent.click(screen.getByRole('button', { name: /自动导出可出片/ }));
    expect(await screen.findByText('开启批量自动导出？')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '同意并导出' }));
    await waitFor(() => {
      expect(runAutoBatch).toHaveBeenCalledWith('proj-1', ['a', 'b'], 3);
    });
    expect(window.localStorage.getItem('dramaclip.auto-export.granted.proj-1')).toBe('1');
  });

  it('已授权且记住上限：点击直接提交，不再弹确认', async () => {
    window.localStorage.setItem('dramaclip.auto-export.granted.proj-1', '1');
    window.localStorage.setItem('dramaclip.auto-export.cap.proj-1', '2');
    const runAutoBatch = vi.fn(() => Promise.resolve(true));
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [plan('a'), plan('b')] }}
        queue={{ ...idleQueue, runAutoBatch }}
        projectId="proj-1"
        episodeCount={2}
        avgBytes={null}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /批量与样片/ }));
    fireEvent.click(screen.getByRole('button', { name: /自动导出可出片/ }));
    expect(screen.queryByText('开启批量自动导出？')).toBeNull();
    await waitFor(() => {
      expect(runAutoBatch).toHaveBeenCalledWith('proj-1', ['a', 'b'], 2);
    });
  });

  it('回执分组呈现跳过与致命停批，仅内容类拒绝给回审查动作', () => {
    const onLocatePlan = vi.fn();
    const report = {
      exports: [
        { plan_id: 'a', export_id: 'e1', job_id: 'j1', status: 'submitted', warnings: ['开场偏短'] },
      ],
      skipped: [
        { plan_id: 'b', reason_code: 'duplicate_overlap', reason: '与已有角度重叠 90%' },
      ],
      rejected: [
        { plan_id: 'c', reason_code: 'missing_copy', reason: '缺少可渲染旁白' },
      ],
      failures: [
        { plan_id: 'd', error: '403 forbidden', fatal: true, reason_code: 'auth' },
      ],
      summary: {
        candidates: 4,
        submitted: 1,
        deduped: 0,
        skipped: 1,
        rejected: 1,
        failed_transient: 0,
        failed_fatal: 1,
      },
      stop_reason: 'fatal_error',
    };
    render(
      <PlanPickList
        batch={{ ...idleBatch, plans: [plan('a'), plan('b'), plan('c'), plan('d')] }}
        queue={{ ...idleQueue, autoReport: report }}
        projectId="proj-1"
        episodeCount={4}
        avgBytes={null}
        onLocatePlan={onLocatePlan}
      />,
    );

    expect(screen.getByTestId('auto-batch-report')).toBeTruthy();
    expect(screen.getByText(/已提交 1 条/)).toBeTruthy();
    expect(screen.getByText('高重叠跳过')).toBeTruthy();
    expect(screen.getByText('致命，已停批')).toBeTruthy();
    expect(screen.getByText(/已停止提交后续方案/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '查看方案' }));
    expect(onLocatePlan).toHaveBeenCalledWith('c');
  });
});
