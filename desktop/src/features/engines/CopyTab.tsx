/** 文案中心：LLM 端点、全局提示词、自定义方案在同一页治理。
 *
 * 三者共同决定成稿：端点决定“谁来写”，全局提示词决定“默认怎么写”，
 * 自定义方案决定“这张卡额外怎么写”。生效优先级固定为：
 * 变体 brief > 全局提示词覆盖 > 代码默认。
 */
import { Alert, Tabs } from 'antd';
import { useState, type ReactElement } from 'react';
import { useLocation } from 'react-router-dom';
import { tokens } from '../../styles/theme';
import { VariantManagerPanel } from '../narration/VariantManager';
import { LlmTab } from './LlmTab';
import { PromptsTab } from './PromptsTab';

export type CopySection = 'models' | 'prompts' | 'variants';

function sectionFromLocation(state: unknown): CopySection {
  if (typeof state !== 'object' || state === null) return 'models';
  const section = (state as { section?: unknown }).section;
  return section === 'prompts' || section === 'variants' ? section : 'models';
}

export function CopyTab(): ReactElement {
  const location = useLocation();
  const [section, setSection] = useState<CopySection>(() => sectionFromLocation(location.state));
  const [modelRefreshKey, setModelRefreshKey] = useState(0);
  const refreshModels = (): void => {
    setModelRefreshKey((key) => key + 1);
  };
  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <Alert
        type="info"
        showIcon
        title="生效优先级：自定义方案槽位 > 全局提示词 > 代码默认"
        description="修改只影响新生成或重掷的方案；已生成方案是快照，不会自动改稿。"
      />
      <Tabs
        activeKey={section}
        onChange={(key) => { setSection(key as CopySection); }}
        items={[
          { key: 'models', label: '模型与端点', children: <LlmTab key={modelRefreshKey} onChanged={refreshModels} /> },
          { key: 'prompts', label: '全局提示词', children: <PromptsTab /> },
          { key: 'variants', label: '自定义方案', children: <VariantManagerPanel showHint={false} /> },
        ]}
      />
    </div>
  );
}
