/** 一级「文案」页面：文案 LLM、全局提示词、自定义方案的统一治理入口。 */
import type { ReactElement } from 'react';
import { PageHeader, PageShell } from '../../components/layout/PageKit';
import { CopyTab } from './CopyTab';

export function CopyPage(): ReactElement {
  return (
    <PageShell>
      <PageHeader
        title="文案"
        desc="配置文案模型、编辑全局提示词、管理自定义方案；三者共同决定成稿质量"
      />
      <CopyTab />
    </PageShell>
  );
}
