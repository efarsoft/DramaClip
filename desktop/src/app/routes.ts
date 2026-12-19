/** 路由清单：与 navItems.ts 一起构成信息架构的两份数据真相源。 */

export const TOP_LEVEL_ROUTES = ['/', '/dramas', '/works', '/tools', '/assets', '/copy', '/engines', '/settings', '/about'] as const;

export const DETAIL_ROUTES = [
  '/drama/:projectId',
  '/assets/:tab',
  '/engines/:tab',
  '/works/:exportId',
] as const;

export const LEGACY_REDIRECTS: Readonly<Record<string, string>> = {
  '/models': '/engines',
  '/projects': '/dramas',
  // 文案模型已成为引擎中心原生 tab（/engines/llm），不再重定向到文案中心。
  '/engines/copy': '/copy',
  '/engines/prompts': '/copy',
};

export const LEGACY_PARAM_REDIRECTS: readonly { from: string; to: string }[] = [
  { from: '/models/:tab', to: '/engines/:tab' },
  // 剧空间合一（W3）：旧双路由重定向到 /drama/:id（focus 分流在 DramaShell 内不再需要——
  // 阶段条锚点已覆盖；旧入口直接落到页顶即可）
  { from: '/projects/:projectId/analysis', to: '/drama/:projectId' },
  { from: '/projects/:projectId/produce', to: '/drama/:projectId' },
];

/** 剧空间合一后的详情路径唯一写法：`focus` 是阶段锚点/子页签，取值见 DramaShell。
 *  各处「跳去那一页」都必须经这里拼，别处再写一遍 `/drama/…?focus=…` 就是第二处真相。
 *  入口默认落在概览：打开一部剧先看懂在做什么，再进入素材分析。 */
export function dramaFocusPath(projectId: string, focus: string): string {
  return `/drama/${projectId}?focus=${focus}`;
}

export type DramaTabId = 'overview' | 'analysis' | 'planning' | 'review' | 'exports';

export const DRAMA_TAB_ORDER: readonly DramaTabId[] = [
  'overview',
  'analysis',
  'planning',
  'review',
  'exports',
];

/** 旧四阶段 focus 与新五段 IA 的映射；非法/缺省值回概览，由壳决定默认页。 */
export function dramaTabFromFocus(focus: string | null | undefined): DramaTabId {
  switch (focus) {
    case 'analysis':
    case 'intake':
      return 'analysis';
    case 'planning':
      return 'planning';
    case 'review':
      return 'review';
    case 'export':
    case 'exports':
      return 'exports';
    case 'overview':
      return 'overview';
    default:
      return 'overview';
  }
}

export function dramaTabPath(projectId: string, tab: DramaTabId): string {
  return dramaFocusPath(projectId, tab === 'exports' ? 'export' : tab);
}

export function dramaEntryPath(projectId: string): string {
  return dramaTabPath(projectId, 'overview');
}

export function dramaProducePath(projectId: string): string {
  return dramaTabPath(projectId, 'planning');
}

export function dramaReviewPath(projectId: string, planId?: string | null): string {
  // dramaTabPath 已带 `?focus=review`，定位具体方案用追加的 plan 参数（审查页一次性聚焦）。
  const base = dramaTabPath(projectId, 'review');
  return planId ? `${base}&plan=${encodeURIComponent(planId)}` : base;
}

export function dramaExportsPath(projectId: string): string {
  return dramaTabPath(projectId, 'exports');
}
