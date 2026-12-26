// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';
import { JobDiagnosticActions } from '../JobDiagnosticActions';
import { EMPTY_NAMES } from '../jobMeta';

const client = vi.hoisted(() => ({
  appPaths: vi.fn(),
  appVersion: vi.fn(),
  revealInFolder: vi.fn(),
}));
const writeText = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  appPaths: client.appPaths,
  appVersion: client.appVersion,
  revealInFolder: client.revealInFolder,
}));

function failedJob(error: string | null): JobInfo {
  return {
    id: 'job-xyz',
    type: 'export',
    ref_id: 'ref-1',
    status: 'failed',
    progress: 1,
    error,
    created_at: 1700000000000,
    updated_at: 1700000001000,
  };
}

function renderActions(job: JobInfo) {
  return render(
    <AntdApp>
      <JobDiagnosticActions job={job} names={EMPTY_NAMES} />
    </AntdApp>,
  );
}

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
  Object.assign(navigator, {
    clipboard: { writeText },
  });
});

beforeEach(() => {
  vi.clearAllMocks();
  client.appVersion.mockResolvedValue('9.9.9');
  client.appPaths.mockResolvedValue({ logs: 'D:/data/logs' });
  client.revealInFolder.mockResolvedValue({ ok: true });
  writeText.mockResolvedValue(undefined);
});

afterEach(() => {
  cleanup();
});

describe('JobDiagnosticActions', () => {
  it('错误带具体日志时直接定位该文件，不再请求目录', async () => {
    renderActions(failedJob('进程退出\n完整日志：D:/data/logs/ffmpeg-9.log'));

    fireEvent.click(screen.getByRole('button', { name: '打开日志文件' }));

    await waitFor(() => {
      expect(client.revealInFolder).toHaveBeenCalledWith('D:/data/logs/ffmpeg-9.log');
    });
    expect(client.appPaths).not.toHaveBeenCalled();
  });

  it('错误没有日志路径时回退打开全局日志目录', async () => {
    renderActions(failedJob('磁盘空间不足'));

    fireEvent.click(screen.getByRole('button', { name: '打开日志目录' }));

    await waitFor(() => {
      expect(client.appPaths).toHaveBeenCalledTimes(1);
    });
    expect(client.revealInFolder).toHaveBeenCalledWith('D:/data/logs');
  });

  it('复制诊断把版本、日志目录与错误原文写入剪贴板', async () => {
    renderActions(failedJob('渲染失败：编码器退出'));

    fireEvent.click(screen.getByRole('button', { name: '复制诊断' }));

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledTimes(1);
    });
    const text = String(writeText.mock.calls[0]?.[0] ?? '');
    expect(text).toContain('job-xyz');
    expect(text).toContain('渲染失败：编码器退出');
    expect(text).toContain('D:/data/logs');
    expect(text).toContain('9.9.9');
  });

  it('主进程打不开路径时不抛异常', async () => {
    client.revealInFolder.mockResolvedValue({ ok: false, reason: '路径不在允许范围' });
    renderActions(failedJob('磁盘空间不足'));

    fireEvent.click(screen.getByRole('button', { name: '打开日志目录' }));

    await waitFor(() => {
      expect(client.revealInFolder).toHaveBeenCalled();
    });
  });
});
