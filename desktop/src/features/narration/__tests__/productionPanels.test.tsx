// @vitest-environment jsdom
/**
 * 规划生成 / 审查方案 / 成片记录是三个保活面板，按 focus 路由只显示当前一个。
 *
 * 回归：面板根节点同时带 `hidden` 属性和内联 `display:flex` 时，内联样式会盖掉浏览器
 * 对 [hidden] 的默认 `display:none`，导致审查工作台整段堆在规划页下方（真机截图实锤）。
 * jsdom 不做 CSS 级联，因此这里直接断言内联 display 这个唯一生效的显隐开关。
 */
import { cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ProductionPage } from '../ProductionPage';

vi.mock('../../../services/client', () => ({
  projectApi: {
    get: vi.fn(() =>
      Promise.resolve({ project: { id: 'p1', name: '测试剧' }, episodes: [] }),
    ),
  },
  exportApi: { list: vi.fn(() => Promise.resolve([])) },
  settingsApi: { get: vi.fn(() => Promise.resolve({})) },
}));

vi.mock('../../../stores/ui', () => ({
  useUiStore: (selector: (state: unknown) => unknown) =>
    selector({ serviceState: 'starting', setCurrentProjectId: vi.fn() }),
}));

vi.mock('../../../stores/lastDrama', () => ({ rememberDrama: vi.fn() }));

vi.mock('../usePlanBatch', () => ({
  usePlanBatch: () => ({
    planning: false,
    percent: 0,
    stageText: '',
    error: '',
    failDetail: '',
    batchId: null,
    spec: null,
    plans: [],
    run: vi.fn(),
    rerollOne: vi.fn(),
    rerollMany: vi.fn(),
    cancel: vi.fn(),
  }),
}));

vi.mock('../useExportQueue', () => ({ useExportQueue: () => ({}) }));
vi.mock('../useFocusScroll', () => ({
  useFocusScroll: () => ({ planningRef: { current: null }, exportRef: { current: null } }),
}));
vi.mock('../useGenerationScope', () => ({
  useGenerationScope: () => ({
    scope: {},
    setScope: vi.fn(),
    scopeError: '',
    requestEpisodeIds: null,
  }),
}));
vi.mock('../useModeRecommendation', () => ({
  useModeRecommendation: () => ({ recommendation: null, recLoading: false, reroll: vi.fn() }),
}));

vi.mock('../ModePicker', () => ({ ModePicker: () => <div data-testid="mode-picker" /> }));
vi.mock('../PlanPickList', () => ({ PlanPickList: () => <div data-testid="plan-pick-list" /> }));
vi.mock('../PlanQueue', () => ({ PlanQueue: () => <div data-testid="plan-queue" /> }));
vi.mock('../EpisodeScopeCard', () => ({ EpisodeScopeCard: () => null }));
vi.mock('../RawClipOptionsCard', () => ({ RawClipOptionsCard: () => null }));
vi.mock('../StyleSelectCard', () => ({ StyleSelectCard: () => null }));
vi.mock('../ExportsCard', () => ({ ExportsCard: () => null }));
vi.mock('../../voices/ProjectVoiceField', () => ({ ProjectVoiceSection: () => null }));

vi.mock('../../../components/layout/PageKit', () => ({
  PageShell: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  PageHeader: () => <header />,
  PageFooter: () => <footer />,
}));

vi.mock('../../../components/modeMeta', () => ({
  selectableModeCards: () => [],
  useModeCards: () => [],
  useModeTemplates: () => [],
}));

function panel(container: HTMLElement, id: string): CSSStyleDeclaration {
  const el = container.querySelector<HTMLElement>(`#${id}`);
  if (el === null) throw new Error(`缺少面板 #${id}`);
  return el.style;
}

function renderAt(focus: string): HTMLElement {
  const { container } = render(
    <MemoryRouter initialEntries={[`/?focus=${focus}`]}>
      <ProductionPage />
    </MemoryRouter>,
  );
  return container;
}

afterEach(() => {
  cleanup();
});

describe('ProductionPage 保活面板显隐', () => {
  it('focus=planning：只显示规划面板，审查与成片面板 display:none', () => {
    const view = renderAt('planning');
    expect(panel(view, 'drama-section-planning').display).toBe('flex');
    expect(panel(view, 'drama-section-review').display).toBe('none');
    expect(panel(view, 'drama-section-export').display).toBe('none');
  });

  it('focus=review：只显示审查面板，规划与成片面板 display:none', () => {
    const view = renderAt('review');
    expect(panel(view, 'drama-section-review').display).toBe('flex');
    expect(panel(view, 'drama-section-planning').display).toBe('none');
    expect(panel(view, 'drama-section-export').display).toBe('none');
  });
});
