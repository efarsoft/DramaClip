// @vitest-environment jsdom
/** 配乐运行时统一槽：只报 audio.cpp 状态，不再提供 music-venv 安装入口。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { bgmApi } from '../../../services/client';
import { useUiStore } from '../../../stores/ui';
import { MusicRuntimeSlot } from '../MusicRuntimeSlot';

vi.mock('../../../services/client', () => ({
  bgmApi: { runtimeStatus: vi.fn() },
}));

function show(): void {
  render(<MusicRuntimeSlot />);
}

beforeEach(() => {
  vi.clearAllMocks();
  useUiStore.setState({ serviceState: 'ready' });
  vi.mocked(bgmApi.runtimeStatus).mockResolvedValue({
    installed: true,
    dir: 'C:/tools/audio.cpp',
    torch_variant: 'audio.cpp',
  });
});
afterEach(cleanup);

describe('MusicRuntimeSlot', () => {
  it('已安装时报 audio.cpp 就绪', async () => {
    show();
    expect(await screen.findByText(/配乐运行时已就绪（audio.cpp）/)).toBeTruthy();
  });

  it('未安装时只给 audio.cpp 统一入口，不提交旧安装作业', async () => {
    vi.mocked(bgmApi.runtimeStatus).mockResolvedValue({
      installed: false,
      dir: '',
      torch_variant: 'audio.cpp',
    });
    show();
    expect(await screen.findByText(/配乐运行时未安装/)).toBeTruthy();
    expect(screen.getByRole('link', { name: '去安装 audio.cpp' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /安装运行环境/ })).toBeNull();
  });
});
