/** 无剧空态（H3 §5.3）：图标 + 一句话 + 唯一 primary「新增项目」。
 *  环境准备事项在可关闭的 SetupHints 里，其勾选/关闭逻辑由 SetupHints 自己的测试覆盖。
 *  DSS §3.1「每屏 primary 至多 1 个」：提示卡的动作都是文字按钮，不算 primary。 */
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { EmptyWorkbench } from '../EmptyWorkbench';

const DISMISS_KEY = 'dramaclip.setup-hints-dismissed-v1';

function installedModels(): ModelInfo[] {
  return [
    { kind: 'asr', required: true, status: 'installed' } as unknown as ModelInfo,
  ];
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(cleanup);

function renderEmpty(
  models: Parameters<typeof EmptyWorkbench>[0]['models'] = installedModels(),
  llmBaseUrl = 'http://llm.example',
) {
  const onCreate = vi.fn();
  const view = render(
    <MemoryRouter>
      <EmptyWorkbench
        creating={false}
        onCreate={onCreate}
        models={models}
        llmBaseUrl={llmBaseUrl}
      />
    </MemoryRouter>,
  );
  return { ...view, onCreate };
}

describe('EmptyWorkbench', () => {
  it('只保留标题、一句话与新建入口；环境就绪时不显示准备提示', () => {
    renderEmpty();
    expect(screen.getByRole('heading', { name: '还没有剧' })).toBeTruthy();
    expect(screen.getByText(/从一个素材文件夹开始/)).toBeTruthy();
    expect(screen.queryByRole('region', { name: '环境准备提示' })).toBeNull();
  });

  it('环境未就绪时给出轻提示，但 primary 仍只有「新增项目」一个', () => {
    const { onCreate } = renderEmpty(null, '');
    expect(screen.getByRole('region', { name: '环境准备提示' })).toBeTruthy();
    expect(screen.getByText(/文案引擎未配置/)).toBeTruthy();

    const primaries = document.querySelectorAll<HTMLElement>('.ant-btn-primary');
    expect(primaries).toHaveLength(1);
    expect(primaries[0]?.textContent).toContain('新增项目');
    primaries[0]?.click();
    expect(onCreate).toHaveBeenCalledTimes(1);
  });

  it('建剧中时主按钮进入 loading 态', () => {
    render(
      <MemoryRouter>
        <EmptyWorkbench creating onCreate={vi.fn()} models={installedModels()} llmBaseUrl="http://x" />
      </MemoryRouter>,
    );
    const primary = document.querySelector<HTMLElement>('.ant-btn-primary');
    expect(primary?.textContent).toContain('新增项目');
    // AntD 6 loading 以类名/aria 表达，不保证挂原生 disabled 属性。
    expect(primary?.classList.contains('ant-btn-loading')).toBe(true);
  });

  it('不承诺任何未实装的能力（无拖放、无下载短剧、无网盘）', () => {
    const { container } = renderEmpty(null, '');
    const text = container.textContent;
    for (const banned of ['拖', '下载短剧', '网盘', '授权书', '即将']) {
      expect(text, `空态文案里出现了 ${banned}`).not.toContain(banned);
    }
  });

  it('本地已记住关闭偏好时不再显示提示', () => {
    window.localStorage.setItem(DISMISS_KEY, '1');
    renderEmpty(null, '');
    expect(screen.queryByRole('region', { name: '环境准备提示' })).toBeNull();
  });
});
