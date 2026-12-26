// @vitest-environment jsdom
/**
 * 命名建议区块：列出带证据的建议；采纳只把精确键交给后端并在成功后通知刷新；
 * 忽略不写映射；无待确认项时收敛为一个扫描入口。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { CharacterSuggestionsBlock } from '../CharacterSuggestionsBlock';
import type { CharacterSuggestion } from '@dramaclip/protocol';

const { list, resolve, resolveAi, adopt, dismiss } = vi.hoisted(() => ({
  list: vi.fn(),
  resolve: vi.fn(),
  resolveAi: vi.fn(),
  adopt: vi.fn(),
  dismiss: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  analysisApi: {
    characterSuggestions: list,
    characterResolve: resolve,
    characterResolveAi: resolveAi,
    characterAdopt: adopt,
    characterDismiss: dismiss,
  },
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function suggestion(overrides: Partial<CharacterSuggestion> = {}): CharacterSuggestion {
  return {
    episode_id: 'e1',
    episode_number: 1,
    speaker_key: '1|S02',
    label: 'S02',
    name: '子瑶',
    confidence: 'high',
    score: 5,
    self_reports: 0,
    vocative_replies: 3,
    evidence: [{ kind: 'vocative_reply', text: '子瑶，你听我解释。', at: 0 }],
    source: 'rule',
    status: 'pending',
    updated_at: 1,
    ...overrides,
  };
}

function renderBlock(onApplied = vi.fn()) {
  return render(
    <AntdApp>
      <CharacterSuggestionsBlock projectId="p1" onApplied={onApplied} />
    </AntdApp>,
  );
}

it('列出建议名、集号与证据，采纳后用返回的 pending 刷新并通知父层', async () => {
  list.mockResolvedValue({ suggestions: [suggestion()] });
  adopt.mockResolvedValue({
    ok: true,
    adopted: [],
    count: 1,
    overridden: 0,
    warnings: [],
    bible: { rebuilt: true },
    pending: [],
  });
  const onApplied = vi.fn();
  renderBlock(onApplied);

  expect(await screen.findByText('子瑶')).toBeTruthy();
  expect(screen.getByText(/第1集/)).toBeTruthy();
  expect(screen.getByText(/子瑶，你听我解释/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: /^采\s*纳$/ }));

  await waitFor(() => {
    expect(adopt).toHaveBeenCalledWith('p1', { keys: ['1|S02'] });
  });
  await waitFor(() => {
    expect(onApplied).toHaveBeenCalledTimes(1);
  });
  expect(onApplied).toHaveBeenCalledWith({ count: 1, pendingCount: 0 });
  // pending 清空后收敛为 AI/规则两个扫描入口。
  expect(await screen.findByRole('button', { name: /AI\s*全篇解析角色/ })).toBeTruthy();
});

it('忽略只调 dismiss，不触发采纳刷新', async () => {
  list.mockResolvedValue({ suggestions: [suggestion()] });
  dismiss.mockResolvedValue({ ok: true, dismissed: 1, pending: [] });
  const onApplied = vi.fn();
  renderBlock(onApplied);

  await screen.findByText('子瑶');
  fireEvent.click(screen.getByRole('button', { name: /^忽\s*略$/ }));

  await waitFor(() => {
    expect(dismiss).toHaveBeenCalledWith('p1', ['1|S02']);
  });
  expect(adopt).not.toHaveBeenCalled();
  expect(onApplied).not.toHaveBeenCalled();
});

it('无待确认项时显示规则扫描入口，点击触发 resolve', async () => {
  list.mockResolvedValue({ suggestions: [] });
  resolve.mockResolvedValue({ suggestions: [], generated: 0, episodes_scanned: 3 });
  renderBlock();

  const scan = await screen.findByRole('button', { name: /仅按称呼/ });
  fireEvent.click(scan);
  await waitFor(() => {
    expect(resolve).toHaveBeenCalledWith('p1');
  });
});

it('空态 AI 按钮调用 characterResolveAi 并展示 AI 来源建议', async () => {
  list.mockResolvedValue({ suggestions: [] });
  resolveAi.mockResolvedValue({
    suggestions: [
      suggestion({
        source: 'llm',
        evidence: [{ kind: 'llm', text: '结合全篇称谓推断', at: 0 }],
      }),
    ],
    generated: 1,
    episodes_scanned: 1,
    llm_candidates: 1,
    rule_candidates: 0,
    sources: { llm: 1, rule: 0 },
  });
  renderBlock();

  fireEvent.click(await screen.findByRole('button', { name: /AI\s*全篇解析角色/ }));

  await waitFor(() => {
    expect(resolveAi).toHaveBeenCalledWith('p1');
  });
  expect(await screen.findByText('子瑶')).toBeTruthy();
  expect(screen.getByText('AI 全篇')).toBeTruthy();
  expect(screen.getByText(/结合全篇称谓推断/)).toBeTruthy();
});

it('AI 解析失败（如未配置 Key）不写入建议且入口仍可重试', async () => {
  list.mockResolvedValue({ suggestions: [] });
  resolveAi.mockRejectedValue(new Error('尚未配置大模型：请先在模型中心填写 API Key'));
  renderBlock();

  const button = await screen.findByRole('button', { name: /AI\s*全篇解析角色/ });
  fireEvent.click(button);

  await waitFor(() => {
    expect(resolveAi).toHaveBeenCalledWith('p1');
  });
  // 失败后仍是空态入口，可再次点击，没有把异常建议渲染出来。
  expect(await screen.findByRole('button', { name: /AI\s*全篇解析角色/ })).toBeTruthy();
});

it('全部采纳把当前 pending 的键一次性提交', async () => {
  list.mockResolvedValue({
    suggestions: [
      suggestion(),
      suggestion({ speaker_key: '2|S01', episode_id: 'e2', episode_number: 2, name: '晏辰' }),
    ],
  });
  adopt.mockResolvedValue({
    ok: true,
    adopted: [],
    count: 2,
    overridden: 0,
    warnings: [],
    bible: { rebuilt: true },
    pending: [],
  });
  renderBlock();

  await screen.findByText('子瑶');
  fireEvent.click(screen.getByRole('button', { name: '全部采纳' }));

  await waitFor(() => {
    expect(adopt).toHaveBeenCalledWith('p1', { keys: ['1|S02', '2|S01'] });
  });
});

it('采纳高置信只提交 high 行，中置信保留', async () => {
  list.mockResolvedValue({
    suggestions: [
      suggestion(),
      suggestion({
        speaker_key: '2|S01',
        episode_id: 'e2',
        episode_number: 2,
        name: '晏辰',
        confidence: 'medium',
      }),
    ],
  });
  adopt.mockResolvedValue({
    ok: true,
    adopted: [],
    count: 1,
    overridden: 0,
    warnings: [],
    bible: { rebuilt: true },
    pending: [],
  });
  renderBlock();

  await screen.findByText('子瑶');
  fireEvent.click(screen.getByRole('button', { name: /采纳高置信（1）/ }));

  await waitFor(() => {
    expect(adopt).toHaveBeenCalledWith('p1', { keys: ['1|S02'] });
  });
});
