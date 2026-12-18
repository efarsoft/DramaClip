/** 一级「文案中心」页面：提示词模板与出片预设的治理入口；模型端点归引擎中心。 */
import type { ReactElement } from 'react';
import { PageHeader, PageShell } from '../../components/layout/PageKit';
import { CopyTab } from './CopyTab';

export function CopyPage(): ReactElement {
  return (
    <PageShell>
      <PageHeader
        title="文案中心"
        desc="维护提示词模板、管理出片预设；文案模型与云端端点在「引擎 → 文案模型 LLM」配置"
      />
      <CopyTab />
    </PageShell>
  );
}
