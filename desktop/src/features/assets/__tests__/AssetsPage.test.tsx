// @vitest-environment jsdom
/** 资源库 IA：音色与 BGM 分开页签，引擎中心不再承载内容资产。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { AssetsPage } from '../AssetsPage';

vi.mock('../../../services/client', () => ({
  settingsApi: { get: vi.fn(() => Promise.resolve({ 'tts.engine': 'audiocpp' })) },
  voiceApi: {
    list: vi.fn(() => Promise.resolve([])),
    projectState: vi.fn(() => Promise.resolve({ voice_profile_id: '' })),
  },
  projectApi: { list: vi.fn(() => Promise.resolve([])) },
  bgmApi: {
    library: vi.fn(() => Promise.resolve({ groups: [], tracks: [] })),
    rescan: vi.fn(() => Promise.resolve({ tracks: 0, skipped: [] })),
    importTracks: vi.fn(() => Promise.resolve({ total: 0, imported: [], skipped: [] })),
  },
  pickFolder: vi.fn(() => Promise.resolve(null)),
  pickAudioFiles: vi.fn(() => Promise.resolve([])),
  mediaUrl: (path: string) => path,
}));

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
      // jsdom 不做布局，尺寸观察交给真浏览器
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

afterEach(cleanup);

function show(entry: string): void {
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AntdApp><AssetsPage /></AntdApp>
    </MemoryRouter>,
  );
}

describe('资源库', () => {
  it('默认落音色库，空态与导入入口都在', async () => {
    show('/assets');
    expect(await screen.findByText('还没有音色')).toBeTruthy();
    expect(screen.getByRole('button', { name: /导入参考音/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /BGM 曲库/ })).toBeTruthy();
  });

  it('BGM 深链落曲库，空态给三条就位方式', async () => {
    show('/assets/bgm');
    expect(await screen.findByText(/曲库为空——三种就位方式/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /重扫目录/ })).toBeTruthy();
  });

  it('页签可切换，路由与内容一起变', async () => {
    show('/assets/voices');
    await screen.findByText('还没有音色');
    fireEvent.click(screen.getByRole('button', { name: /BGM 曲库/ }));
    expect(await screen.findByText(/曲库为空——三种就位方式/)).toBeTruthy();
  });
});
