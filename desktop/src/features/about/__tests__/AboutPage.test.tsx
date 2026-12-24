/** 关于独立页面：内容分区齐全、版本取数、「打开」入口渲染。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { systemApi } from '../../../services/client';

vi.mock('../../../services/client', () => ({
  localRuntimeApi: {
    status: vi.fn().mockResolvedValue({
      installed: true, dir: '', torch_variant: 'cuda',
      groups: { indextts: true, funasr: true, kokoro: true, torch: true },
    }),
    install: vi.fn().mockResolvedValue({ job_id: 'j-local' }),
  },
  appVersion: vi.fn().mockResolvedValue('2.0.0'),
  appPaths: vi.fn().mockResolvedValue({
    root: 'D:/data', outputs: 'D:/data/outputs', models: 'D:/data/models', logs: 'D:/data/logs',
    trash: 'D:/data/.trash',
  }),
  revealInFolder: vi.fn().mockResolvedValue({ ok: true }),
  systemApi: { ping: vi.fn().mockResolvedValue({ service_version: '2.0.0', protocol_version: 1 }) },
  audiocppRuntimeApi: {
    status: vi.fn().mockResolvedValue({
      installed: true, exe: '', tag: 'v-test', variant: 'vulkan', files: [], recommended_variant: 'vulkan',
    }),
  },
  llamaRuntimeApi: {
    status: vi.fn().mockResolvedValue({
      installed: true, exe: '', tag: 'b-test', variant: 'vulkan', files: [], recommended_variant: 'vulkan',
    }),
  },
}));

import { AboutPage } from '../AboutPage';

afterEach(cleanup);

function page(): void {
  render(
    <MemoryRouter>
      <AntdApp>
        <AboutPage />
      </AntdApp>
    </MemoryRouter>,
  );
}

describe('AboutPage', () => {
  it('页面标题与侧栏底部入口一致', () => {
    page();
    expect(screen.getByRole('heading', { name: '帮助与关于' })).toBeTruthy();
  });

  it('页头挂载飞书使用手册外链，新窗口交主进程转系统浏览器', () => {
    page();
    const manual = screen.getByRole('link', { name: /使\s*用\s*手\s*册/ });
    expect(manual.getAttribute('href')).toContain('/docx/N0ZGdWUrjoeJ9uxydZAcAw4Inzh');
    expect(manual.getAttribute('target')).toBe('_blank');
  });

  it('分区齐全：项目信息/下载与安装/版本/数据入口/开源许可/授权声明', () => {
    page();
    for (const text of [
      '项目信息', '下载与安装', '版本', '本地数据与目录', '开源许可', '授权与合规声明',
      'DramaClip',
    ]) {
      expect(screen.getByText(text), `缺 ${text}`).toBeTruthy();
    }
  });

  it('下载与安装：固定网盘地址与运行时导入指引可见', async () => {
    page();
    const quark = screen.getByRole('link', { name: /夸克网盘/ });
    expect(quark.getAttribute('href')).toBe('https://pan.quark.cn/s/394acc57fdfa');
    expect(quark.textContent).toContain('KJXN');
    const baidu = screen.getByRole('link', { name: /百度网盘/ });
    expect(baidu.getAttribute('href')).toBe('https://pan.baidu.com/s/1ZgZv9nahcA4UQQrSLGy1zg?pwd=pvsf');
    expect(baidu.textContent).toContain('pvsf');
    expect(screen.getByText(/DramaClip-runtimes/)).toBeTruthy();
    expect(screen.getByText(/从本地离线包导入/)).toBeTruthy();
    expect(await screen.findByText(/本机建议下载/)).toBeTruthy();
    expect(screen.getByText(/audio\.cpp \/ vulkan/)).toBeTruthy();
    expect(screen.getByText(/llama\.cpp \/ vulkan/)).toBeTruthy();
  });

  it('合规声明区分本地媒体处理与可选云端外发', () => {
    page();
    expect(screen.getByText(/原始视频文件与项目数据库默认留在本机/)).toBeTruthy();
    expect(screen.getByText(/引擎中心会标注服务商、计费、关闭方式与本地替代/)).toBeTruthy();
    expect(screen.getByText(/音频分片 \/ 画面帧 \/ 配乐风格描述/)).toBeTruthy();
  });

  it('联系与反馈=公众号与交流群两码并存', () => {
    page();
    expect(screen.getByText('联系与反馈')).toBeTruthy();
    expect(screen.getByAltText('微信公众号二维码')).toBeTruthy();
    expect(screen.getByAltText(/微信群二维码/)).toBeTruthy();
    expect(screen.getByText(/7 天有效/)).toBeTruthy();
  });

  it('本地数据已迁至设置：关于页只保留跳转入口，不再列五个目录打开行', () => {
    page();
    expect(screen.getByRole('button', { name: '前往存储与目录' })).toBeTruthy();
    expect(screen.queryByText('成品目录')).toBeNull();
    expect(screen.queryByText('日志（含 LLM 留痕）')).toBeNull();
    expect(screen.queryAllByText('打开')).toHaveLength(0);
  });

  it('版权行在页尾', () => {
    page();
    expect(screen.getByText(/© 2026 DramaClip/)).toBeTruthy();
  });
});

/**
 * 规格 H3 §3.3：ping 被 catch 吞掉后，版本行永远挂着「…」——用户读到的是「马上就出」，
 * 真相是「这一屏答不上来」。终局无数必须 `—` + 原话 + 重试。
 */
describe('版本行的取数终态', () => {
  afterEach(() => {
    vi.mocked(systemApi.ping).mockReset();
    vi.mocked(systemApi.ping).mockResolvedValue({ service_version: '2.0.0', protocol_version: 1 });
  });

  it('服务版本取不到：— + 原话常驻 + 重试，不再挂「…」', async () => {
    vi.mocked(systemApi.ping).mockRejectedValueOnce(new Error('sidecar 无响应'));
    page();
    expect(await screen.findByText(/取不到：sidecar 无响应/)).toBeTruthy();
    expect(screen.getByText('—')).toBeTruthy();
    expect(screen.queryByText('…')).toBeNull();
  });

  it('重试取回了：故障行消失、版本回到 v 号', async () => {
    vi.mocked(systemApi.ping).mockRejectedValueOnce(new Error('sidecar 无响应'));
    page();
    await screen.findByText(/取不到：sidecar 无响应/);
    fireEvent.click(screen.getByRole('button', { name: /^重\s?试$/ }));
    await waitFor(() => {
      expect(screen.queryByText(/取不到：/)).toBeNull();
    });
    expect(screen.getAllByText('v2.0.0')).toHaveLength(2);
  });
});
