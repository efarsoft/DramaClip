// @vitest-environment jsdom
/** 统一运行环境页只负责聚合，不复制各运行时的探测/安装逻辑。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useUiStore } from '../../../stores/ui';
import { RuntimeTab } from '../RuntimeTab';

vi.mock('../GpuCard', () => ({ GpuCard: () => <div>GPU 状态卡</div> }));
vi.mock('../MachinePanel', () => ({ MachinePanel: () => <div>本机条件卡</div> }));
vi.mock('../AudiocppRuntimeSlot', () => ({ AudiocppRuntimeSlot: () => <div>语音运行时槽</div> }));
vi.mock('../LocalRuntimeSlot', () => ({ LocalRuntimeSlot: () => <div>本地智能运行时槽</div> }));
vi.mock('../LlamaRuntimeSlot', () => ({ LlamaRuntimeSlot: () => <div>视觉运行时槽</div> }));
vi.mock('../MusicRuntimeSlot', () => ({ MusicRuntimeSlot: () => <div>配乐运行时槽</div> }));
vi.mock('../useGpuInfo', () => ({ useGpuInfo: () => ({ info: null, refresh: vi.fn() }) }));

beforeEach(() => { useUiStore.setState({ serviceState: 'ready' }); });
afterEach(cleanup);

describe('RuntimeTab', () => {
  it('基础环境 + GPU/本机 + 四类运行时同屏展示', () => {
    render(<RuntimeTab models={[]} settings={{}} ffmpegVersion="FFmpeg 8.1.1" />);
    expect(screen.getByText('基础运行环境')).toBeTruthy();
    expect(screen.getByText(/FFmpeg：FFmpeg 8.1.1/)).toBeTruthy();
    expect(screen.getByText('GPU 状态卡')).toBeTruthy();
    expect(screen.getByText('本机条件卡')).toBeTruthy();
    expect(screen.getByText('语音运行时槽')).toBeTruthy();
    expect(screen.getByText('本地智能运行时槽')).toBeTruthy();
    expect(screen.getByText('视觉运行时槽')).toBeTruthy();
    expect(screen.getByText('配乐运行时槽')).toBeTruthy();
  });
});
