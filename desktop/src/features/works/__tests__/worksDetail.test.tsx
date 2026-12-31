// @vitest-environment jsdom
/**
 * 成片详情页（09-10 §4.5）：追溯链（角度金标签 + 取材集区间 + 去方案区）、
 * 自检分区（未检可补测）、完整路径上屏；方案已删如实说断链；
 * 成片旁挂时间轴（output.srt）逐句可点定位——没有≠失败，读不到≠没有。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { useUiStore } from '../../../stores/ui';
import { WorksDetailPage } from '../WorksDetailPage';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  selfcheck: vi.fn(),
  projectGet: vi.fn(),
  rpc: vi.fn(),
  generate: vi.fn(),
  update: vi.fn(),
  save: vi.fn(),
  publishPack: vi.fn(),
  setCta: vi.fn(),
  platformCovers: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  exportApi: { get: api.get, selfcheck: api.selfcheck, platformCovers: api.platformCovers },
  projectApi: { get: api.projectGet },
  rpc: api.rpc,
  titlesApi: {
    generate: api.generate,
    update: api.update,
    publishPack: api.publishPack,
    setCta: api.setCta,
  },
  mediaUrl: (path: string) => `dramaclip://local/${path}`,
  revealInFolder: vi.fn().mockResolvedValue({ ok: true }),
  pickFolder: vi.fn().mockResolvedValue(null),
  copyFiles: vi.fn(),
  saveTextFile: api.save,
}));

const JOB = {
  id: 'w1',
  project_id: 'p1',
  status: 'completed',
  progress: 100,
  created_at: 0,
  output_path: 'D:/data/outputs/p1/film_a1b2c3.mp4',
  narration_plan_id: 'plan1',
  narration_mode: 'full_narration',
  duration_s: 134,
  size_bytes: 268435456,
  completed_at: 1758600000000,
  selfcheck: null,
  selfcheck_state: null,
};

beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  }));
  class NoResizeObserver {
    observe(): void {
      // 浮层尺寸由真浏览器观察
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

function page(): void {
  render(
    <MemoryRouter initialEntries={['/works/w1']}>
      <AntdApp>
        <Routes>
          <Route path="/works/:exportId" element={<WorksDetailPage />} />
        </Routes>
      </AntdApp>
    </MemoryRouter>,
  );
}

/** 旁挂时间轴的真实形状（后端 subtitle/srt.py 的 format_srt）：序号 + 成片内起止时间码 + 一行字幕。 */
const FILM_SRT =
  '1\n00:00:02,000 --> 00:00:04,000\n她替嫁三年\n\n2\n00:00:12,000 --> 00:00:13,500\n一纸休书当场念出\n';

/** media 协议的三种读盘结果都能观测（preview-protocol.ts：404=不在、403/500=读不了），所以「没有」与「失败」必须分开。 */
function stubSrtFetch(read: { ok: boolean; status: number; body?: string }): void {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: read.ok,
      status: read.status,
      text: (): Promise<string> => Promise.resolve(read.body ?? ''),
    }),
  );
}

beforeEach(() => {
  useUiStore.getState().setServiceState('ready');
  api.get.mockResolvedValue(JOB);
  api.projectGet.mockResolvedValue({
    project: { id: 'p1', name: '替嫁新娘' },
    episodes: [
      { id: 'e1', episode_number: 4 },
      { id: 'e2', episode_number: 11 },
    ],
  });
  api.rpc.mockResolvedValue({
    plan: {
      titles: [],
      angle: '替身真相',
      episode_ids: ['e1', 'e2'],
      plan_data: { narration_texts: [] },
    },
  });
  api.selfcheck.mockResolvedValue({ ok: true, job_id: 'j1', queued: 1 });
  // 逐平台发布包分区挂载即发 RPC：给空包/空封面，详情页其余用例不被新分区刷屏
  // checklist 必带（协议 v0.2.5 起 result 必含五动作项），空包时给空数组
  api.publishPack.mockResolvedValue({
    title: '', caption: null, tags: [], cta_id: null, cta_line: null,
    cta_options: [], platforms: {}, checklist: [],
  });
  api.setCta.mockResolvedValue({ ok: true, cta_id: null });
  api.platformCovers.mockResolvedValue({
    ok: true, covers: {}, skipped: {},
    ai_covers: { status: 'disabled', reason: '未配置云端图片模型', candidates: [] },
  });
  // 旁挂时间轴默认「文件不在」：详情页其余用例不该被一次真实的读盘失败刷屏
  stubSrtFetch({ ok: false, status: 404 });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('追溯链', () => {
  it('角度金标签 + 取材集区间 + 完整路径', async () => {
    page();
    expect(await screen.findByText('替身真相')).toBeTruthy();
    expect(await screen.findByText('取材 EP04–EP11')).toBeTruthy();
    expect(screen.getByText('D:/data/outputs/p1/film_a1b2c3.mp4')).toBeTruthy();
    expect(screen.getByRole('button', { name: /去方案区/ }).hasAttribute('disabled')).toBe(false);
    expect(screen.queryByText(/本页只读/)).toBeNull();
  }, 15_000);

  it('方案已删：如实说断链，去方案区禁用且禁用理由可见（规格 §2.5）', async () => {
    api.get.mockResolvedValue({ ...JOB, narration_plan_id: undefined });
    page();
    expect(await screen.findByText('方案已删除，追溯链断')).toBeTruthy();
    expect(screen.getByRole('button', { name: /去方案区/ }).hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('方案已删除：本页只读，回跳方案区不可用')).toBeTruthy();
  });
});

describe('候选标题选用', () => {
  /** 星标互斥的三条候选——服务端 `narration.update_titles` 收的是整表。 */
  const threeTitles = [
    { text: '替嫁三年换来一纸休书', selected: false },
    { text: '皇后变卖首饰', selected: false },
    { text: '她替哥哥入宫', selected: false },
  ];

  function withTitles(titles: unknown[]): void {
    api.rpc.mockResolvedValue({
      plan: {
        titles,
        angle: '替身真相',
        episode_ids: [],
        plan_data: { narration_texts: [] },
      },
    });
  }

  it('点星标：整表提交 narration.update_titles（星标不再是假动作）', async () => {
    withTitles(threeTitles);
    api.update.mockResolvedValue({ titles: [threeTitles[0], { ...threeTitles[1], selected: true }, threeTitles[2]] });
    page();
    fireEvent.click(await screen.findByText('皇后变卖首饰'));
    await vi.waitFor(() => {
      expect(api.update).toHaveBeenCalledWith('plan1', [
        threeTitles[0],
        { text: '皇后变卖首饰', selected: true },
        threeTitles[2],
      ]);
    });
    // 选用回声取服务端返回值，且互斥：只有被点的那条亮星
    expect(await screen.findByText('皇后变卖首饰')).toBeTruthy();
    await vi.waitFor(() => {
      expect(document.querySelectorAll('.anticon-star')).toHaveLength(1);
    });
  });

  it('落库失败：原因常驻可见，星标不亮（服务端才是选用态的真相源）', async () => {
    withTitles(threeTitles);
    api.update.mockRejectedValue(new Error('服务未就绪'));
    page();
    fireEvent.click(await screen.findByText('皇后变卖首饰'));
    expect(await screen.findByText('标题选用未保存：服务未就绪')).toBeTruthy();
    expect(document.querySelectorAll('.anticon-star')).toHaveLength(0);
  });

  it('刷新后星标仍在：选用态读回自 plan.titles，不靠本地 state', async () => {
    withTitles([threeTitles[0], { ...threeTitles[1], selected: true }, threeTitles[2]]);
    page();
    expect(await screen.findByText('皇后变卖首饰')).toBeTruthy();
    expect(document.querySelectorAll('.anticon-star')).toHaveLength(1);
  });

  it('重新生成失败：常驻原因（toast 会自己消失，账不能跟着消失）', async () => {
    withTitles(threeTitles);
    api.generate.mockRejectedValue(new Error('文案模型超时'));
    page();
    // 有候选时按钮出「重新生成」，无候选才出「生成候选标题」
    fireEvent.click(await screen.findByRole('button', { name: /重新生成/ }));
    expect(await screen.findByText('生成候选标题失败：文案模型超时')).toBeTruthy();
  });

  it('方案已删：空态不再指向一个不在场的「生成候选标题」按钮（规格 §2.4）', async () => {
    api.get.mockResolvedValue({ ...JOB, narration_plan_id: undefined });
    page();
    expect(await screen.findByText('方案已删除，追溯链断')).toBeTruthy();
    expect(screen.queryByText(/点击「生成候选标题」/)).toBeNull();
    expect(screen.getByText('方案已删除，候选标题与发布文案无从生成')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /生成候选标题/ })).toBeNull();
  });
});

describe('自检分区', () => {
  it('从未自检：说明文案 + 补测此片真发 RPC', async () => {
    page();
    // 四项徽章的度量原文都如实写「从未自检」，页脚另有一句操作指引
    expect(await screen.findAllByText('从未自检')).toHaveLength(4);
    expect(screen.getByText(/从未自检——「补测此片」/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /补测此片/ }));
    await vi.waitFor(() => {
      expect(api.selfcheck).toHaveBeenCalledWith(['w1']);
    });
  });

  it('四项之外的读数也上屏：响度读数、开场质检（服务端一直在写，此前界面一行都没有）', async () => {
    api.get.mockResolvedValue({
      ...JOB,
      selfcheck_state: 'passed',
      selfcheck: {
        checked_at: 1758600000000,
        duration: { pass: true, measured_s: 134, budget_s: 134, tolerance_s: 10.7 },
        narration: { pass: true, has_audio: true, expected: 'many', planned_segments: 8 },
        silence: { pass: true, mean_volume_db: -23.4 },
        freeze: { pass: true, max_freeze_s: 0 },
        opening: { pass: true, window_s: 3, mean_volume_db: -18.2, reason: '开场 3s 有可闻声（mean -18.2 dB）' },
        loudness: {
          status: 'measured',
          pass: false,
          limit_lu: 0.5,
          measured_i: -14.6,
          measured_tp: -1.2,
          lra: 8.4,
          target_i: -14,
          target_tp: -1.5,
          deviation_lu: 0.6,
        },
        contact_sheet: 'D:/data/contact_sheets/j1.png',
      },
    });
    page();
    expect(await screen.findByText(/综合响度 -14\.6 LUFS（目标 -14\.0，偏 0\.6 LU，超出 ±0\.5 LU）/)).toBeTruthy();
    expect(screen.getByText('✓ 开场有可闻声')).toBeTruthy();
    expect(screen.getByText('开场 3s 有可闻声（mean -18.2 dB）')).toBeTruthy();
  });

  it('成绩单带拼图：出「一眼看」，点开是 16 格成片拼图', async () => {
    api.get.mockResolvedValue({
      ...JOB,
      selfcheck_state: 'passed',
      selfcheck: {
        checked_at: 1758600000000,
        duration: { pass: true, measured_s: 134, budget_s: 134, tolerance_s: 10.7 },
        narration: { pass: true, has_audio: true, expected: 'many', planned_segments: 8 },
        silence: { pass: true, mean_volume_db: -23.4 },
        freeze: { pass: true, max_freeze_s: 0 },
        contact_sheet: 'D:/data/contact_sheets/j1.png',
      },
    });
    page();
    const button = await screen.findByRole('button', { name: /一眼看/ });
    expect(screen.queryByAltText('成片 16 格拼图')).toBeNull();
    fireEvent.click(button);
    const img = await screen.findByAltText('成片 16 格拼图');
    expect(img.getAttribute('src')).toBe('dramaclip://local/D:/data/contact_sheets/j1.png');
    expect(screen.getByText(/按成片时长均匀抽 16 帧/)).toBeTruthy();
  });

  it('成绩单没有拼图（老账/生成失败）：不给「一眼看」，不留点开是空的按钮', async () => {
    api.get.mockResolvedValue({
      ...JOB,
      selfcheck_state: 'passed',
      selfcheck: {
        checked_at: 1758600000000,
        duration: { pass: true, measured_s: 134, budget_s: 134, tolerance_s: 10.7 },
        narration: { pass: true, has_audio: true, expected: 'many', planned_segments: 8 },
        silence: { pass: true, mean_volume_db: -23.4 },
        freeze: { pass: true, max_freeze_s: 0 },
      },
    });
    page();
    await screen.findByRole('button', { name: /重测此片/ });
    expect(screen.queryByRole('button', { name: /一眼看/ })).toBeNull();
  });
});

describe('发布物料', () => {
  it('方案带发布文案/话题标签：随候选标题区一并上屏', async () => {
    api.rpc.mockResolvedValue({
      plan: {
        titles: [{ text: '替嫁新娘当众揭穿真心', selected: true }],
        publish_meta: { caption: '她替嫁三年，换来一纸休书。结局在全集。', tags: ['短剧推荐', '爽剧'] },
        plan_data: { narration_texts: [] },
      },
    });
    page();
    expect(await screen.findByText('她替嫁三年，换来一纸休书。结局在全集。')).toBeTruthy();
    expect(screen.getByText('#短剧推荐 #爽剧')).toBeTruthy();
  });

  it('旧方案无发布物料：只有标题列表，不渲染空行', async () => {
    page();
    expect(await screen.findByText('替身真相')).toBeTruthy();
    expect(screen.queryByText('发布文案')).toBeNull();
  });
});

describe('成片逐句核对', () => {
  it('旁挂时间轴渲染成可点行，点一行把成片播到那一句', async () => {
    stubSrtFetch({ ok: true, status: 200, body: FILM_SRT });
    page();
    expect(await screen.findByText('一纸休书当场念出')).toBeTruthy();
    expect(screen.getByText('0:12')).toBeTruthy();
    fireEvent.click(screen.getByText('一纸休书当场念出'));
    expect(document.querySelector('video')?.currentTime).toBe(12);
    // §1.4 诚实边界：口径悬浮可见，界面不得写成「精确到语音」
    expect(document.querySelector('[title="时间轴取自烧录字幕的分行时刻，非语音对齐"]')).not.toBeNull();
  });

  it('文件确实不在（404）：说「没有逐句时间轴」，不报成失败', async () => {
    page();
    expect(await screen.findByText('本条没有逐句时间轴（旧成片 / 该模式不烧字幕）')).toBeTruthy();
    expect(screen.queryByText(/加载失败/)).toBeNull();
    expect(screen.queryByRole('button', { name: /保存 SRT/ })).toBeNull();
  });

  it('读得到地址却读失败（500）：常驻报错，不伪装成「没有」', async () => {
    stubSrtFetch({ ok: false, status: 500 });
    page();
    expect(await screen.findByText(/逐句时间轴加载失败/)).toBeTruthy();
    expect(screen.queryByText('本条没有逐句时间轴（旧成片 / 该模式不烧字幕）')).toBeNull();
  });

  it('保存 SRT：读旁挂文件走原生保存框（与工具箱同一个动作同名）', async () => {
    stubSrtFetch({ ok: true, status: 200, body: FILM_SRT });
    api.save.mockResolvedValue('D:/out/film_a1b2c3.srt');
    page();
    fireEvent.click(await screen.findByRole('button', { name: /保存 SRT/ }));
    await waitFor(() => {
      expect(api.save).toHaveBeenCalledWith('film_a1b2c3.srt', FILM_SRT);
    });
  });

  it('没有时间轴时回退到文案列表：内部段 id 不上屏', async () => {    api.rpc.mockResolvedValue({
      plan: {
        titles: [],
        angle: '替身真相',
        episode_ids: [],
        plan_data: { narration_texts: [{ id: 'narr_7c31', text: '皇后变卖首饰' }] },
      },
    });
    page();
    expect(await screen.findByText('皇后变卖首饰')).toBeTruthy();
    expect(screen.queryByText('narr_7c31')).toBeNull();
  });

  it('盘上没有成片文件：不挂空 src 的播放器，如实说文件不在', async () => {
    api.get.mockResolvedValue({ ...JOB, status: 'failed', output_path: undefined, error: '编剧模型超时' });
    page();
    expect(await screen.findByText('替身真相')).toBeTruthy();
    expect(document.querySelector('video')).toBeNull();
    expect(screen.getByText('成片文件还不在盘上（未完成或已删除）')).toBeTruthy();
  });
});

describe('逐平台发布包', () => {
  /** 逐平台发布包分区的最小真实形状：默认平台「抖音」有条目即可上屏。 */
  const packWith = (
    title: string,
    checklist: { label: string; satisfied: boolean; note: string }[] = [],
  ) => ({
    title,
    caption: null,
    tags: [],
    cta_id: null,
    cta_line: null,
    cta_options: [],
    platforms: {
      抖音: {
        title,
        title_fits: true,
        caption: null,
        tags: [],
        cover_ratio: [9, 16],
        ai_declaration: '发布页勾选 AI 生成声明',
      },
    },
    checklist,
  });

  /** 服务端 build_checklist 的形状：五动作项，前 3 项恒人工，后 2 项依配置判满足。 */
  const sampleChecklist = [
    { label: '☐ 授权覆盖：确认本剧推广链接在你的授权范围内，工具不代为证明授权', satisfied: false, note: '需人工确认，工具不代为证明授权' },
    { label: '☐ 挂载链接：发布前点进挂载链接/小程序确认可正常打开并落到本剧，防死链', satisfied: false, note: '需人工点验，工具不代查' },
    { label: '☐ 标题封面相符：核对发布页标题与封面与成片内容一致，悬念可以、标题党不行', satisfied: false, note: '需人工核对' },
    { label: '☑ 全程剧名：推广切片出品方要求全程带剧名——开启「出片 → 剧名常驻层」', satisfied: true, note: '' },
    { label: '☑ 话题组：发布时带上实测高频话题（#好剧推荐 #短剧推荐 #因为一个片段看了整部剧 #短剧）', satisfied: true, note: '' },
  ];

  it('标题选用后发布包随之重拉：不再展示旧标题（planId 没变也要刷新）', async () => {
    api.rpc.mockResolvedValue({
      plan: {
        titles: [{ text: '旧标题', selected: false }],
        angle: '替身真相',
        episode_ids: [],
        plan_data: { narration_texts: [] },
      },
    });
    // 服务端语义：publish_pack 与详情页读同一份库快照——update_titles 落库后重拉必得新标题
    api.publishPack.mockImplementation(() =>
      Promise.resolve(packWith(api.update.mock.calls.length > 0 ? '新标题' : '旧标题')),
    );
    api.update.mockResolvedValue({ titles: [{ text: '新标题', selected: true }] });
    page();
    // 标题区与发布包各渲染一份「旧标题」（发布包 RPC 晚一步到，等到两份齐）
    await vi.waitFor(async () => {
      expect(await screen.findAllByText('旧标题')).toHaveLength(2);
    });
    const callsBefore = api.publishPack.mock.calls.length;
    const titleRow = screen.getAllByText('旧标题').at(0);
    if (titleRow === undefined) throw new Error('候选标题行不在场');
    fireEvent.click(titleRow);
    await vi.waitFor(() => {
      expect(api.publishPack.mock.calls.length).toBeGreaterThan(callsBefore);
    });
    await vi.waitFor(async () => {
      expect(await screen.findAllByText('新标题')).toHaveLength(2);
    });
  });

  it('选择 IAA 话术后保存并重拉发布包', async () => {
    api.publishPack.mockResolvedValue({
      ...packWith('当选标题'),
      cta_options: [
        { id: 'iaa_free', label: '免费看全集（红果/免费剧）' },
        { id: 'paid_suspense', label: '充值解锁悬念' },
      ],
    });
    page();
    await screen.findByText('当选标题');
    const callsBefore = api.publishPack.mock.calls.length;
    const ctaSelect = screen.getAllByRole('combobox')[0];
    if (ctaSelect === undefined) throw new Error('话术下拉框不在场');
    fireEvent.mouseDown(ctaSelect);
    fireEvent.click(await screen.findByText('免费看全集（红果/免费剧）'));
    await vi.waitFor(() => {
      expect(api.setCta).toHaveBeenCalledWith('plan1', 'iaa_free');
      expect(api.publishPack.mock.calls.length).toBeGreaterThan(callsBefore);
    });
  });

  it('RPC 失败：常驻「加载失败」与重试，不永久加载中；重试成功恢复', async () => {
    api.publishPack.mockRejectedValue(new Error('服务未就绪'));
    page();
    expect(await screen.findByText(/发布包加载失败/)).toBeTruthy();
    expect(screen.queryByText(/发布包加载中/)).toBeNull();
    api.publishPack.mockResolvedValue(packWith('恢复后的标题'));
    fireEvent.click(screen.getByRole('button', { name: /重试/ }));
    expect(await screen.findByText('恢复后的标题')).toBeTruthy();
    expect(screen.queryByText(/发布包加载失败/)).toBeNull();
  });

  it('发布前自查清单上屏：五动作项 + 满足项前缀☑/未满足项带补充说明 + 一键复制', async () => {
    api.publishPack.mockResolvedValue(packWith('当选标题', sampleChecklist));
    page();
    // 分区标题「发布前自查」上屏，五项 label 全在场（waitFor 等 React 更新落地，
    // 不靠 publishPack Promise 解析与同步断言的时序对齐——并发跑时那会 flaky）
    expect(await screen.findByText('发布前自查')).toBeTruthy();
    for (const item of sampleChecklist) {
      await vi.waitFor(() => {
        expect(screen.getAllByText(item.label).length).toBeGreaterThan(0);
      });
    }
    // 满足项（☑）不渲染 note；未满足项（☐）的 note 渲染在「（…）」内——按包含匹配
    const unsatisfied = sampleChecklist.find((i) => !i.satisfied && i.note !== '');
    if (unsatisfied !== undefined) {
      await vi.waitFor(() => {
        const notes = screen.getAllByText(unsatisfied.note, { exact: false });
        expect(notes.length).toBeGreaterThan(0);
      });
    }
    // 「复制清单」按钮在场且未禁用（checklist 非空）
    await vi.waitFor(() => {
      expect(screen.getByRole('button', { name: /复制清单/ })).toBeTruthy();
      expect(screen.getByRole('button', { name: /复制清单/ }).hasAttribute('disabled')).toBe(false);
    });
  });

  it('checklist 为空时：复制清单按钮禁用（如实不假绿）', async () => {
    api.publishPack.mockResolvedValue(packWith('当选标题', []));
    page();
    expect(await screen.findByText('当选标题')).toBeTruthy();
    expect(screen.getByRole('button', { name: /复制清单/ }).hasAttribute('disabled')).toBe(true);
  });
});

describe('AI 备选封面', () => {
  const readyManifest = {
    status: 'ready' as const,
    selected: null,
    candidates: [
      { id: 'clean', path: 'D:/data/covers/e1.ai.clean.jpg', prompt: 'clean', model: 'gpt-image-1', ai_generated: true },
      { id: 'poster', path: 'D:/data/covers/e1.ai.poster.jpg', prompt: 'poster', model: 'gpt-image-1', ai_generated: true },
    ],
  };

  it('展示两版候选并可选用为发布封面；取消选用传空 cover_id', async () => {
    api.platformCovers.mockImplementation((_id: string, options?: { action?: string; coverId?: string }) => {
      if (options?.action === 'select_ai_cover') {
        return Promise.resolve({
          ok: true,
          covers: {},
          skipped: {},
          ai_covers: { ...readyManifest, selected: options.coverId === '' ? null : options.coverId },
        });
      }
      return Promise.resolve({ ok: true, covers: {}, skipped: {}, ai_covers: readyManifest });
    });
    page();
    const buttons = await screen.findAllByRole('button', { name: /选为发布封面/ });
    expect(buttons).toHaveLength(2);
    expect(screen.getByAltText('AI 候选封面 去字扩图').getAttribute('src')).toContain('dramaclip://local/');
    const first = buttons[0];
    if (first === undefined) throw new Error('AI 候选封面按钮不在场');
    fireEvent.click(first);
    expect(await screen.findByText('去字扩图（已选用）')).toBeTruthy();
    expect(api.platformCovers).toHaveBeenCalledWith('w1', { action: 'select_ai_cover', coverId: 'clean' });
    fireEvent.click(await screen.findByRole('button', { name: /取消选用/ }));
    await vi.waitFor(() => {
      expect(api.platformCovers).toHaveBeenCalledWith('w1', { action: 'select_ai_cover', coverId: '' });
      expect(screen.queryByRole('button', { name: /取消选用/ })).toBeNull();
    });
  });

  it('读取失败展示原文并可刷新恢复', async () => {
    api.platformCovers.mockRejectedValueOnce(new Error('服务未就绪'));
    page();
    expect(await screen.findByText(/AI 备选封面读取失败：服务未就绪/)).toBeTruthy();
    api.platformCovers.mockResolvedValue({
      ok: true, covers: {}, skipped: {},
      ai_covers: { status: 'disabled', reason: '未配置云端图片模型', candidates: [] },
    });
    fireEvent.click(screen.getByRole('button', { name: /刷新 AI 封面/ }));
    expect(await screen.findByText('未配置云端图片模型')).toBeTruthy();
  });
});
