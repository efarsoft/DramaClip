// @vitest-environment jsdom
/**
 * 概览面板被 DramaShell 保活：说话人映射在分析页变更后，必须靠跨面板事件主动重载，
 * 否则关键人物一直停在旧的「S0x 未命名」。只响应同一项目的事件。
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ProjectOverview } from '@dramaclip/protocol';
import { useOverview } from '../useOverview';
import {
  SPEAKER_MAPPING_CHANGED_EVENT,
} from '../../../services/speakerMappingEvents';

const overview = vi.fn<(projectId: string) => Promise<ProjectOverview>>();

vi.mock('../../../services/client', () => ({
  projectApi: {
    overview: (projectId: string) => overview(projectId),
    overviewNarrative: vi.fn(),
  },
}));

function overviewReply(): ProjectOverview {
  return {
    narrative: { state: 'ready' },
    analyzed_numbers: [],
  } as unknown as ProjectOverview;
}

afterEach(() => {
  overview.mockReset();
});

it('同一项目的映射变更事件触发概览重新拉取', async () => {
  overview.mockResolvedValue(overviewReply());
  renderHook(() => useOverview('p1'));

  await waitFor(() => { expect(overview).toHaveBeenCalledTimes(1); });

  act(() => {
    window.dispatchEvent(
      new CustomEvent(SPEAKER_MAPPING_CHANGED_EVENT, { detail: { projectId: 'p1' } }),
    );
  });

  await waitFor(() => { expect(overview).toHaveBeenCalledTimes(2); });
  expect(overview).toHaveBeenLastCalledWith('p1');
});

it('其他项目的映射事件不触发本概览重载', async () => {
  overview.mockResolvedValue(overviewReply());
  renderHook(() => useOverview('p1'));

  await waitFor(() => { expect(overview).toHaveBeenCalledTimes(1); });

  act(() => {
    window.dispatchEvent(
      new CustomEvent(SPEAKER_MAPPING_CHANGED_EVENT, { detail: { projectId: 'other' } }),
    );
  });

  // 给事件回调一个执行窗口，确认调用数没有从 1 增长。
  await Promise.resolve();
  expect(overview).toHaveBeenCalledTimes(1);
});
