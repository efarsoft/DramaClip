// @vitest-environment jsdom
/** 剧级默认话术：读回当前设置、选了写 publish.cta_id、清空写 null（服务端据此回退无话术）。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ProjectCtaField } from '../ProjectCtaField';

const api = vi.hoisted(() => ({
  get: vi.fn<(id: string) => Promise<unknown>>(),
  updateSettings: vi.fn<(id: string, settings: Record<string, unknown>) => Promise<unknown>>(),
}));

vi.mock('../../../services/client', () => ({
  projectApi: {
    get: (id: string) => api.get(id),
    updateSettings: (id: string, s: Record<string, unknown>) => api.updateSettings(id, s),
  },
}));

function renderField(): void {
  render(
    <AntdApp>
      <ProjectCtaField projectId="p1" />
    </AntdApp>,
  );
}

async function pick(label: string): Promise<void> {
  const combobox = screen.getByLabelText('本剧默认话术');
  fireEvent.mouseDown(combobox.parentElement ?? combobox);
  const option = await screen.findByText(label, { selector: '.ant-select-item-option-content' });
  fireEvent.click(option);
}

beforeEach(() => {
  class NoResizeObserver {
    observe(): void {
      // 尺寸观察交给真浏览器
    }

    unobserve(): void {
      // 同上
    }

    disconnect(): void {
      // 同上
    }
  }
  globalThis.ResizeObserver = NoResizeObserver;
  api.get.mockResolvedValue({ project: { settings: { 'publish.cta_id': 'paid_suspense' } } });
  api.updateSettings.mockResolvedValue({ project_id: 'p1', settings: {} });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ProjectCtaField', () => {
  it('读回剧已设的默认话术', async () => {
    renderField();
    await waitFor(() => {
      expect(screen.getByText('充值解锁悬念')).toBeTruthy();
    });
  });

  it('选一档 → updateSettings 写 publish.cta_id', async () => {
    renderField();
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith('p1');
    });
    await pick('免费看全集（红果/免费剧）');
    await waitFor(() => {
      expect(api.updateSettings).toHaveBeenCalledWith('p1', { 'publish.cta_id': 'iaa_free' });
    });
  });

  it('清空 → 写 null（回退无话术）', async () => {
    renderField();
    await waitFor(() => {
      expect(api.get).toHaveBeenCalled();
    });
    // 从已设「充值解锁」改选「未设」才是真实变更（选当前值不触发写）
    await pick('未设（各方案单独选）');
    await waitFor(() => {
      expect(api.updateSettings).toHaveBeenCalledWith('p1', { 'publish.cta_id': null });
    });
  });
});
