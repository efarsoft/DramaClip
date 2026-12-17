// @vitest-environment jsdom
/** 一键串装链的状态机钉：audio.cpp 语音运行时 → MOSS 识别模型。
 *  断点自愈（动手前先查现状）、失败进 error 且重试从断点续走、取消回 idle。 */
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useOnboardingChain } from '../useOnboardingChain';
import { RECOMMENDED_CHAIN } from '../onboardingModel';

const status = vi.hoisted(() => vi.fn());
const installRuntime = vi.hoisted(() => vi.fn());
const jobGet = vi.hoisted(() => vi.fn());
const jobList = vi.hoisted(() => vi.fn());
const jobCancel = vi.hoisted(() => vi.fn());
const download = vi.hoisted(() => vi.fn());
const list = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  audiocppRuntimeApi: {
    status: (...a: unknown[]): unknown => status(...a),
    install: (...a: unknown[]): unknown => installRuntime(...a),
  },
  jobsApi: {
    get: (...a: unknown[]): unknown => jobGet(...a),
    list: (...a: unknown[]): unknown => jobList(...a),
    cancel: (...a: unknown[]): unknown => jobCancel(...a),
  },
  modelsApi: {
    download: (modelId: string, source?: string): unknown => download(modelId, source),
    list: (...a: unknown[]): unknown => list(...a),
  },
}));

const installedIds = new Set<string>();

function asrRows(): unknown[] {
  return RECOMMENDED_CHAIN.map((model_id) => ({
    model_id,
    kind: 'asr',
    name: 'MOSS 识别',
    status: installedIds.has(model_id) ? 'installed' : 'not_installed',
  }));
}

beforeEach(() => {
  vi.useFakeTimers();
  installedIds.clear();
  status.mockReset();
  installRuntime.mockReset();
  jobGet.mockReset();
  jobList.mockReset();
  jobCancel.mockReset();
  download.mockReset();
  list.mockReset();
  list.mockImplementation(() => Promise.resolve(asrRows()));
  jobList.mockResolvedValue({ jobs: [] });
  download.mockImplementation((modelId: string) => {
    installedIds.add(modelId);
    return Promise.resolve({ job_id: 'd1' });
  });
});

afterEach(() => {
  vi.useRealTimers();
});

async function driveUntil(
  result: { current: { phase: { kind: string } } },
  cond: () => boolean,
  maxTicks = 40,
): Promise<void> {
  for (let i = 0; i < maxTicks; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_000);
    });
    if (cond()) return;
  }
  throw new Error(`链未在 ${String(maxTicks)} 轮内到位：phase=${result.current.phase.kind}`);
}

it('缺运行时→装→下 MOSS 模型→done+回调一次', async () => {
  status.mockResolvedValue({ installed: false, variant: '', dir: '' });
  installRuntime.mockResolvedValue({ job_id: 'rt1' });
  jobGet.mockResolvedValueOnce({ job: { status: 'running', progress: 30, label: '下载 audio.cpp' } }).mockResolvedValue({
    job: { status: 'completed', progress: 100, label: '' },
  });
  const onChanged = vi.fn();
  const { result } = renderHook(() => useOnboardingChain(onChanged));
  act(() => {
    result.current.startRecommended();
  });
  await driveUntil(result, () => result.current.phase.kind === 'done');
  expect(installRuntime).toHaveBeenCalledTimes(1);
  expect(download.mock.calls.map((c: unknown[]) => c[0])).toEqual(RECOMMENDED_CHAIN);
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('运行时已就绪：跳过 install 直接下模型', async () => {
  status.mockResolvedValue({ installed: true, variant: 'cuda124', dir: 'C:/rt' });
  const onChanged = vi.fn();
  const { result } = renderHook(() => useOnboardingChain(onChanged));
  act(() => {
    result.current.startRecommended();
  });
  await driveUntil(result, () => result.current.phase.kind === 'done');
  expect(installRuntime).not.toHaveBeenCalled();
  expect(download.mock.calls.map((c: unknown[]) => c[0])).toEqual(RECOMMENDED_CHAIN);
});

it('模型已装：直接 done，不重复下载', async () => {
  status.mockResolvedValue({ installed: true, variant: 'cuda124', dir: 'C:/rt' });
  installedIds.add('audiocpp-moss-asr');
  const onChanged = vi.fn();
  const { result } = renderHook(() => useOnboardingChain(onChanged));
  act(() => {
    result.current.startRecommended();
  });
  await driveUntil(result, () => result.current.phase.kind === 'done');
  expect(download).not.toHaveBeenCalled();
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('运行时安装失败：error 带原话；重试换 completed 后走到 done', async () => {
  status.mockResolvedValue({ installed: false, variant: '', dir: '' });
  installRuntime.mockResolvedValue({ job_id: 'rt1' });
  jobGet.mockResolvedValue({ job: { status: 'failed', progress: 10, label: '', error: '磁盘空间不足' } });
  const onChanged = vi.fn();
  const { result } = renderHook(() => useOnboardingChain(onChanged));
  act(() => {
    result.current.startRecommended();
  });
  await driveUntil(result, () => result.current.phase.kind === 'error');
  const failedPhase = result.current.phase;
  if (failedPhase.kind !== 'error') throw new Error('unreachable');
  expect(failedPhase.problem).toContain('磁盘空间不足');
  expect(download).not.toHaveBeenCalled();

  jobGet.mockResolvedValue({ job: { status: 'completed', progress: 100, label: '' } });
  act(() => {
    result.current.startRecommended();
  });
  await driveUntil(result, () => result.current.phase.kind === 'done');
  expect(download.mock.calls.map((c: unknown[]) => c[0])).toEqual(RECOMMENDED_CHAIN);
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('取消：链回 idle，不把界面留在进行态', async () => {
  status.mockResolvedValue({ installed: true, variant: 'cuda124', dir: 'C:/rt' });
  jobList.mockResolvedValue({
    jobs: [{ id: 'j1', type: 'model_download', ref_id: 'audiocpp-moss-asr' }],
  });
  const onChanged = vi.fn();
  const { result } = renderHook(() => useOnboardingChain(onChanged));
  act(() => {
    result.current.startRecommended();
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3_000);
  });
  act(() => {
    result.current.cancel();
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3_000);
  });
  expect(result.current.phase.kind).toBe('idle');
  expect(onChanged).not.toHaveBeenCalled();
});