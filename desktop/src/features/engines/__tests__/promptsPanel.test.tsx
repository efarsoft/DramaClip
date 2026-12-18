/** 提示词页容器：默认选中、搜索空态、只看已修改、编辑入口。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PromptsTab } from '../PromptsTab';

const list = vi.hoisted(() => vi.fn());
const save = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  promptsApi: {
    list: (): unknown => list(),
    save: (key: string, text: string): unknown => save(key, text),
    reset: vi.fn(() => Promise.resolve({ ok: true })),
  },
}));

const ROWS = [
  {
    key: 'prompt.genre_system',
    title: '题材分类',
    description: '每集分析都跑一次，判定该集主导题材。',
    default: '题材默认正文',
    current: '题材默认正文',
    overridden: false,
    stage: 'analysis',
  },
  {
    key: 'prompt.conflict_system',
    title: '冲突打分',
    description: '逐场景打 0–100 冲突分。',
    default: '冲突默认正文',
    current: '冲突默认正文',
    overridden: false,
    stage: 'analysis',
  },
  {
    key: 'prompt.titles_system',
    title: '候选标题',
    description: '发布前生成八条标题。',
    default: '标题默认正文',
    current: '我改过的标题指令',
    overridden: true,
    stage: 'publish',
  },
];

afterEach(() => {
  cleanup();
  list.mockReset();
  save.mockReset();
});

// antd 的 Modal/Input 在 jsdom 里要 ResizeObserver：不 stub 会在打开弹窗那一步炸掉
class ResizeObserverStub {
  observe(): void {
    // 尺寸变化由真浏览器管
  }
  unobserve(): void {
    // 同上
  }
  disconnect(): void {
    // 同上
  }
}
vi.stubGlobal('ResizeObserver', ResizeObserverStub);

async function renderLoaded(): Promise<void> {
  list.mockResolvedValue({ prompts: ROWS });
  render(
    <AntdApp>
      <PromptsTab />
    </AntdApp>,
  );
  // 标题同时出现在左栏行与右栏标题里，所以按描述等：描述只在右栏出现一次
  await waitFor(() => {
    expect(screen.getByText(ROWS[0]?.description ?? '')).not.toBeNull();
  });
}

describe('PromptsTab', () => {
  it('默认选中第一条：右栏立刻给出「这条何时跑」', async () => {
    await renderLoaded();
    expect(screen.getAllByText('题材分类').length).toBeGreaterThan(0);
    expect(screen.getByText(ROWS[0]?.description ?? '')).not.toBeNull();
  });

  it('搜索无命中时右栏明说没有匹配，不保留上一条内容', async () => {
    await renderLoaded();
    const box = screen.getByPlaceholderText('搜标题、说明、正文或键');
    fireEvent.change(box, { target: { value: '完全搜不到' } });
    expect(document.body.textContent).toContain('没有匹配的提示词');
    expect(screen.queryByText(ROWS[0]?.description ?? '')).toBeNull();
  });

  it('搜索命中正文也能找到对应条目', async () => {
    await renderLoaded();
    const box = screen.getByPlaceholderText('搜标题、说明、正文或键');
    fireEvent.change(box, { target: { value: '我改过的标题指令' } });
    expect(screen.getAllByText('候选标题').length).toBeGreaterThan(0);
  });

  it('切到「已修改」分段：列表只剩覆盖过的那条', async () => {
    await renderLoaded();
    fireEvent.click(screen.getByText('已修改 1'));
    expect(screen.queryAllByText('题材分类')).toHaveLength(0);
    expect(screen.getAllByText('候选标题').length).toBeGreaterThan(0);
    expect(screen.getByText(ROWS[2]?.description ?? '')).not.toBeNull();
  });

  it('点「编辑」打开弹窗，草稿灌的是当前生效值', async () => {
    await renderLoaded();
    fireEvent.click(screen.getByText('编辑'));
    // 搜索框也是 textbox：弹窗里的 textarea 排在后面
    const boxes = await screen.findAllByRole('textbox');
    const box = boxes.at(-1) as HTMLTextAreaElement;
    expect(box.value).toBe(ROWS[0]?.current);
  });
});
