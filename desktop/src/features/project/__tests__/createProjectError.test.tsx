// @vitest-environment jsdom
/** 新建项目失败必须说话（2026-12-04 立案）。
 *
 * 事故形状：CreateProjectModal.onSubmit 只有 try/finally，`project.create` /
 * `project.scan_episodes` 失败时弹窗原地不动、按钮转完复位，用户看到的是
 * 「点了新建项目没反应」——出片把服务占满时表现为「出片时无法创建新项目」。
 * 失败原因（RPC 超时 / 目录里没视频）要原样浮出来，且弹窗不关、可直接重试。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CreateProjectModal } from '../ProjectModals';

const pickFolder = vi.hoisted(() => vi.fn(() => Promise.resolve('D:\\素材\\新剧')));

vi.mock('../../../services/client', () => ({
  pickFolder,
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function modal(onCreate: (name: string, folder: string) => Promise<void>, onClose = vi.fn()) {
  render(
    <AntdApp>
      <CreateProjectModal open onClose={onClose} onCreate={onCreate} />
    </AntdApp>,
  );
  return { onClose };
}

async function fillAndSubmit(): Promise<void> {
  fireEvent.change(screen.getByPlaceholderText('如：复仇千金'), { target: { value: '新剧' } });
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹' }));
  const ok = await screen.findByRole('button', { name: '创建并扫描' });
  await waitFor(() => {
    expect((ok as HTMLButtonElement).disabled).toBe(false);
  });
  fireEvent.click(ok);
}

describe('CreateProjectModal 失败可见', () => {
  it('扫集超时：提示超时原因并说明项目可能已建好，弹窗不关', async () => {
    const onClose = vi.fn();
    modal(() => Promise.reject(new Error('RPC 超时: project.scan_episodes')), onClose);
    await fillAndSubmit();
    expect(await screen.findByText(/建项目\/扫集超时/)).toBeTruthy();
    expect(await screen.findByText(/RPC 超时: project.scan_episodes/)).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('业务错误原样浮出（目录里没有视频）', async () => {
    modal(() => Promise.reject(new Error('[ -32103 ] 目录中没有视频文件：D:\\素材\\空目录')));
    await fillAndSubmit();
    expect(await screen.findByText(/建项目失败：.*目录中没有视频文件/)).toBeTruthy();
  });

  it('成功后关闭弹窗，不弹错误', async () => {
    const onClose = vi.fn();
    modal(() => Promise.resolve(), onClose);
    await fillAndSubmit();
    await waitFor(() => {
      expect(onClose).toHaveBeenCalled();
    });
    expect(screen.queryByText(/建项目失败/)).toBeNull();
  });
});
