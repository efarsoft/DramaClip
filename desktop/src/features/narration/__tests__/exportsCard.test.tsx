// @vitest-environment jsdom
/**
 * 出片记录行的去向（规格 §1.6）：整行点击不分状态一律进详情页，
 * 而失败/进行中的行 `output_path` 是空的——点进去是一间黑房子。成功的才进得去。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import type { ExportJob } from '@dramaclip/protocol';
import { ExportsCard } from '../ExportsCard';

const navigated = vi.hoisted(() => vi.fn());
const api = vi.hoisted(() => ({ retry: vi.fn(), reveal: vi.fn() }));

vi.mock('react-router-dom', () => ({ useNavigate: () => navigated }));

vi.mock('../../../services/client', () => ({
  exportApi: { retry: api.retry },
  revealInFolder: api.reveal,
  mediaUrl: (path: string) => `media://${path}`,
}));

function job(status: ExportJob['status'], over: Partial<ExportJob> = {}): ExportJob {
  return {
    id: status === 'completed' ? 'ok1' : 'bad1',
    project_id: 'p1',
    status,
    progress: status === 'completed' ? 100 : 40,
    created_at: 0,
    narration_mode: 'full_narration',
    ...(status === 'completed' ? { output_path: 'D:/data/outputs/p1/film_a1b2c3.mp4' } : {}),
    ...(status === 'failed' ? { error: '编剧模型超时' } : {}),
    ...over,
  };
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
  class NoResizeObserver {
    observe(): void {
      // 浮层尺寸由真浏览器观察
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

beforeEach(() => {
  navigated.mockClear();
  api.retry.mockReset();
  api.reveal.mockReset();
});

afterEach(() => {
  cleanup();
});

function row(statusText: string): HTMLElement {
  // 状态徽章在整张卡片里：点卡片＝点这一行（不靠 cursor 样式选元素，那正是要改的东西）
  const cell = screen.getByText(statusText).closest('article');
  if (cell === null) throw new Error(`找不到状态行：${statusText}`);
  return cell;
}

function card(exports: ExportJob[]): void {
  render(
    <AntdApp>
      <ExportsCard exports={exports} onRefresh={vi.fn()} />
    </AntdApp>,
  );
}

describe('出片记录行的去向', () => {
  it('成功的成片：点整行进详情页', () => {
    card([job('completed')]);
    fireEvent.click(row('完成'));
    expect(navigated).toHaveBeenCalledWith('/works/ok1');
  });

  it('成功的成片：模式名是原生按钮，键盘用户也能进详情', () => {
    card([job('completed')]);
    const open = screen.getByRole('button', { name: '打开成片详情：全片解说' });
    expect(open.tagName).toBe('BUTTON');
    fireEvent.click(open);
    expect(navigated).toHaveBeenCalledWith('/works/ok1');
  });

  it('失败的成片：点整行不进详情页（就地给原因与重试，不把人送进黑房子）', () => {
    card([job('failed')]);
    fireEvent.click(row('失败'));
    expect(navigated).not.toHaveBeenCalled();
  });

  it('进行中的成片：点整行同样不进详情页', () => {
    card([job('running')]);
    fireEvent.click(row('进行中'));
    expect(navigated).not.toHaveBeenCalled();
  });

  it('成功但没有落盘路径（数据异常）：也不进详情页', () => {
    card([job('completed', { output_path: undefined })]);
    fireEvent.click(row('完成'));
    expect(navigated).not.toHaveBeenCalled();
  });

  it('重试被拒：失败原因可见，不静默退回原样', async () => {
    api.retry.mockRejectedValue(new Error('sidecar 已断开'));
    card([job('failed')]);
    // antd 给两字按钮的文案中间插了空格（ accessible 名是「重 试」），正则得容一下
    fireEvent.click(screen.getByRole('button', { name: /^重\s?试$/ }));
    expect(await screen.findByText(/sidecar 已断开/)).toBeTruthy();
  });
});

describe('失败任务回审查定位', () => {
  it('关联了编排方案：「查看方案」带 plan 深链跳回审查页', () => {
    card([job('failed', { narration_plan_id: 'pl1' })]);
    fireEvent.click(screen.getByRole('button', { name: /查\s*看\s*方\s*案/ }));
    expect(navigated).toHaveBeenCalledWith('/drama/p1?focus=review&plan=pl1');
  });

  it('只落了提交链路 plan_id 时也能定位', () => {
    card([job('failed', { plan_id: 'pl2' })]);
    fireEvent.click(screen.getByRole('button', { name: /查\s*看\s*方\s*案/ }));
    expect(navigated).toHaveBeenCalledWith('/drama/p1?focus=review&plan=pl2');
  });

  it('没有关联方案的失败卡不显示「查看方案」，不造假入口', () => {
    card([job('failed')]);
    expect(screen.queryByRole('button', { name: /查\s*看\s*方\s*案/ })).toBeNull();
  });
});

/**
 * 规格 H3 §3.1.4-5：失败行的原话必须在行内可见文本里，重试再失败也不能只靠一枚会过期的 toast。
 * 判据钉在「这一行的文本」上——toast 是另一个传送门，行内永远取不到。
 */
describe('出片失败行的原话常驻', () => {
  it('原因原文进可见文本，不再只留「原因」两个字（§3.1.4）', () => {
    card([job('failed')]);
    expect(row('失败').textContent).toContain('编剧模型超时');
  });

  it('服务端没给原因：如实写「服务端未给出原因」，不整条吞掉（§3.1.4）', () => {
    card([job('failed', { error: undefined })]);
    expect(row('失败').textContent).toContain('服务端未给出原因');
  });

  it('重试再失败：原话常驻行内，转圈停了话还在（§3.1.5）', async () => {
    api.retry.mockRejectedValue(new Error('sidecar 已断开'));
    card([job('failed')]);
    fireEvent.click(screen.getByRole('button', { name: /^重\s?试$/ }));
    await waitFor(() => {
      expect(row('失败').textContent).toContain('重试失败：sidecar 已断开');
    });
  });
});

const LEGACY_ENV_ERROR =
  '导出失败：旁白 long2-intro 合成失败（engine=indextts2）：RuntimeError: IndexTTS 运行环境未就绪：需要隔离 Python 3.11 venv（引擎页「安装运行环境」）。';

// 现行 runtime_copy.py 标记：仍有真实修复落点（与 jobFailure 契约同源）。
const CURRENT_RUNTIME_ERROR =
  '旁白 intro-1 合成失败：RuntimeError: 本地运行环境不可用（语音运行时）：运行时缺失。下一步：到运行环境页修复。';

describe('成片台：状态分桶与交付操作', () => {
  it('已取消是独立终态：不进历史成片，也不给打不开的文件夹操作', () => {
    card([job('cancelled')]);
    expect(screen.getByRole('heading', { name: /已取消/ })).toBeTruthy();
    expect(screen.queryByRole('heading', { name: /历史成片/ })).toBeNull();
    expect(screen.queryByRole('button', { name: '打开文件夹' })).toBeNull();
  });

  it('成品优先：有完成时默认展示历史成片与度量，失败收成顶部摘要而不是错误墙', () => {
    card([
      job('failed', { id: 'f1' }),
      job('completed', { duration_s: 65, size_bytes: 12 * 1048576 }),
    ]);

    expect(screen.getByRole('heading', { name: /历史成片/ })).toBeTruthy();
    expect(screen.queryByRole('heading', { name: /失败与重试/ })).toBeNull();
    expect(screen.getByText('1:05')).toBeTruthy();
    expect(screen.getByText('12.0 MB')).toBeTruthy();

    // 单条失败不做同因聚合，给通用摘要与进入失败队列的入口。
    expect(screen.getByText(/1 条任务失败，需要处理/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /查看失败/ }));
    expect(screen.getByRole('heading', { name: /失败与重试/ })).toBeTruthy();
  });

  it('成品页的多条同因失败摘要带根因；现行运行时故障给修复跳转，不必切进失败队列', () => {
    card([
      job('completed'),
      job('failed', { id: 'f1', error: CURRENT_RUNTIME_ERROR }),
      job('failed', { id: 'f2', error: CURRENT_RUNTIME_ERROR }),
    ]);

    expect(screen.getByRole('heading', { name: /历史成片/ })).toBeTruthy();
    expect(screen.getByText(/2 条失败待处理/)).toBeTruthy();
    expect(screen.getByText(/本地运行环境不可用/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '去运行环境修复' }));
    expect(navigated).toHaveBeenCalledWith('/engines/runtime');
  });

  it('已退役的旧 Python/IndexTTS 错误在成品摘要里不再给修复入口', () => {
    card([
      job('completed'),
      job('failed', { id: 'f1', error: LEGACY_ENV_ERROR.replace('long2-intro', 'a') }),
      job('failed', { id: 'f2', error: LEGACY_ENV_ERROR.replace('long2-intro', 'b') }),
    ]);

    expect(screen.getByText(/IndexTTS 运行环境未就绪/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '去运行环境修复' })).toBeNull();
  });

  it('打开文件夹走 revealInFolder，且不冒泡触发整行进详情', () => {
    card([job('completed')]);
    fireEvent.click(screen.getByRole('button', { name: '打开文件夹' }));
    expect(api.reveal).toHaveBeenCalledWith('D:/data/outputs/p1/film_a1b2c3.mp4');
    expect(navigated).not.toHaveBeenCalled();
  });

  it('完成区是海报网格：有钩帧封面渲染真图，缺封面走占位图标而不是空图片', () => {
    const { unmount } = render(
      <AntdApp>
        <ExportsCard exports={[job('completed', { cover_path: 'D:/covers/a1.jpg' })]} onRefresh={vi.fn()} />
      </AntdApp>,
    );
    const coverImg = document.querySelector('img.dc-ex-poster-img');
    expect(coverImg).not.toBeNull();
    // 用 getAttribute 而非 .src：jsdom 会把 Windows 盘符 D: 当 scheme 规范化。
    expect(coverImg?.getAttribute('src')).toBe('media://D:/covers/a1.jpg');
    unmount();

    card([job('completed', { id: 'ok2' })]);
    expect(document.querySelector('img.dc-ex-poster-img')).toBeNull();
    expect(document.querySelector('.dc-ex-poster-glyph')).not.toBeNull();
  });
});

describe('成片台：同因失败聚合与人话', () => {
  it('同一现行运行时原因的多条失败聚成横幅，去修复跳运行环境页', () => {
    card([
      job('failed', { id: 'f1', error: CURRENT_RUNTIME_ERROR }),
      job('failed', { id: 'f2', error: CURRENT_RUNTIME_ERROR }),
    ]);

    expect(screen.getByText(/2 条失败是同一个原因/)).toBeTruthy();
    // 横幅与每张失败卡都给修复入口；点任一都应跳到运行环境页。
    const fixButtons = screen.getAllByRole('button', { name: '去运行环境修复' });
    expect(fixButtons.length).toBeGreaterThan(0);
    const firstFix = fixButtons[0];
    if (firstFix === undefined) throw new Error('缺少修复按钮');
    fireEvent.click(firstFix);
    expect(navigated).toHaveBeenCalledWith('/engines/runtime');
  });

  it('旧版 Python/IndexTTS 错误给短标题与原文，但不给已失效的修复按钮', () => {
    card([job('failed', { error: LEGACY_ENV_ERROR })]);

    expect(
      screen.getByText('IndexTTS 运行环境未就绪：需要隔离 Python 3.11 venv'),
    ).toBeTruthy();
    expect(row('失败').textContent).toContain('RuntimeError: IndexTTS');
    expect(screen.getByRole('button', { name: /展开完整错误/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '去运行环境修复' })).toBeNull();
  });

  it('认不出的错误不给修复按钮', () => {
    card([job('failed', { error: '素材读取失败：ffmpeg 找不到音频流' })]);
    expect(screen.queryByRole('button', { name: '去运行环境修复' })).toBeNull();
  });
});

describe('成片空态主 CTA', () => {
  it('没有成片记录且带剧 id 时，给「去审查选方案」深链', () => {
    render(
      <AntdApp>
        <ExportsCard exports={[]} onRefresh={vi.fn()} projectId="p1" />
      </AntdApp>,
    );
    fireEvent.click(screen.getByRole('button', { name: '去审查选方案' }));
    expect(navigated).toHaveBeenCalledWith('/drama/p1?focus=review');
  });

  it('拿不到剧 id 时不渲染跳转按钮，不造假入口', () => {
    render(
      <AntdApp>
        <ExportsCard exports={[]} onRefresh={vi.fn()} />
      </AntdApp>,
    );
    expect(screen.queryByRole('button', { name: '去审查选方案' })).toBeNull();
  });
});
