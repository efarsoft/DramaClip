/** 左栏：一行一条读得出「哪条、改没改、多大」，点一行就换右栏。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { PromptInfo } from '@dramaclip/protocol';
import { PromptList } from '../PromptList';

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

  it('每行带字数：判断这条有多臃肿的客观依据', () => {
    renderList();
    expect(document.body.textContent).toContain('7字');
  });

  it('改过的行带状态点，默认行不带', () => {
    const { container } = render(
      <PromptList
        prompts={ROWS}
        activeKey={null}
        query=""
        onlyChanged={false}
        onQuery={() => undefined}
        onOnlyChanged={() => undefined}
        onPick={() => undefined}
      />,
    );
    expect(container.querySelectorAll('[title="已修改"]')).toHaveLength(1);
    expect(container.querySelectorAll('[title="默认"]')).toHaveLength(1);
  });

  it('点一行把 key 交给容器；键盘回车同样生效', () => {
    const onPick = vi.fn();
    renderList({ onPick });
    fireEvent.click(screen.getByText('候选标题'));
    expect(onPick).toHaveBeenCalledWith('prompt.titles_system');
    fireEvent.keyDown(screen.getByText('题材分类'), { key: 'Enter' });
    expect(onPick).toHaveBeenCalledWith('prompt.genre_system');
  });

  it('过滤后没有条目时明说没有匹配，不留空壳', () => {
    renderList({ prompts: [] });
    expect(screen.getByText('没有匹配的提示词')).not.toBeNull();
  });
});
