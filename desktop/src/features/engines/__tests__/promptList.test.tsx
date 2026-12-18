/** 左栏：分组、已改徽标、计数分段、折叠与点选；字数已移到右栏，列表不再显示。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { PromptInfo } from '@dramaclip/protocol';
import { PromptList } from '../PromptList';

beforeAll(() => {
  class NoResizeObserver {
    observe(): void {
      // jsdom 不做布局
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

const ROWS: readonly PromptInfo[] = [
  {
    key: 'prompt.genre_system',
    title: '题材分类',
    description: '每集分析都跑一次',
    default: '默认正文',
    current: '五个字的正文了',
    overridden: false,
    stage: 'analysis',
  },
  {
    key: 'prompt.titles_system',
    title: '候选标题',
    description: '发布前生成标题',
    default: '默认正文',
    current: '改过的正文',
    overridden: true,
    stage: 'publish',
  },
];

function renderList(overrides: Partial<Parameters<typeof PromptList>[0]> = {}): void {
  render(
    <PromptList
      prompts={ROWS}
      activeKey="prompt.genre_system"
      query=""
      onlyChanged={false}
      totalCount={2}
      changedCount={1}
      onQuery={() => undefined}
      onOnlyChanged={() => undefined}
      onPick={() => undefined}
      {...overrides}
    />,
  );
}

describe('PromptList', () => {
  it('按 stage 分组显示组名，不按 key 硬编码', () => {
    renderList();
    expect(screen.getByText('分析')).not.toBeNull();
    expect(screen.getByText('包装')).not.toBeNull();
    expect(screen.getByText('题材分类')).not.toBeNull();
  });

  it('列表不再显示字数，避免与挑选无关的噪音', () => {
    renderList();
    expect(document.body.textContent).not.toContain('字');
  });

  it('改过的行显示「已改」徽标，默认行不显示', () => {
    renderList();
    expect(screen.getAllByText('已改')).toHaveLength(1);
  });

  it('组头显示该组已改数与总数', () => {
    renderList();
    // 包装组里有一条已改：「1 改」+ 总数 1
    expect(screen.getByText('1 改')).not.toBeNull();
  });

  it('点一行把 key 交给容器；键盘回车同样生效', () => {
    const onPick = vi.fn();
    renderList({ onPick });
    fireEvent.click(screen.getByText('候选标题'));
    expect(onPick).toHaveBeenCalledWith('prompt.titles_system');
    fireEvent.keyDown(screen.getByText('题材分类'), { key: 'Enter' });
    expect(onPick).toHaveBeenCalledWith('prompt.genre_system');
  });

  it('全部/已修改分段带计数，切换交给容器', () => {
    const onOnlyChanged = vi.fn();
    renderList({ onOnlyChanged });
    expect(screen.getByText('全部 2')).not.toBeNull();
    expect(screen.getByText('已修改 1')).not.toBeNull();
    fireEvent.click(screen.getByText('已修改 1'));
    expect(onOnlyChanged).toHaveBeenCalledWith(true);
  });

  it('点组头折叠/展开该组条目', () => {
    renderList();
    expect(screen.getByText('题材分类')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /分析/ }));
    expect(screen.queryByText('题材分类')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /分析/ }));
    expect(screen.getByText('题材分类')).not.toBeNull();
  });

  it('过滤后没有条目时明说没有匹配，不留空壳', () => {
    renderList({ prompts: [], totalCount: 0, changedCount: 0 });
    expect(screen.getByText('没有匹配的提示词')).not.toBeNull();
  });
});
