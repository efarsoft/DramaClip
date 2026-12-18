/** 文案中心：提示词模板、出片预设在同一页治理。
 *
 * 文案模型（端点/密钥/启用）已移至「引擎 → 文案模型」：它和 ASR/TTS 一样是
 * 可云端可本地的引擎配置，不该埋在文案治理页。本页只决定「默认怎么写」：
 * 出片预设决定「这张预设额外怎么写」。生效优先级固定为：
 * 模式槽位提示词 > 全局提示词覆盖 > 代码默认。
 */
import { Alert, Button, Tabs } from 'antd';
import { useState, type ReactElement } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { tokens } from '../../styles/theme';
import { TemplateManagerPanel } from '../narration/TemplateManager';
import { PromptsTab } from './PromptsTab';

export type CopySection = 'prompts' | 'templates';

function sectionFromLocation(state: unknown): CopySection {
  if (typeof state === 'object' && state !== null) {
    const section = (state as { section?: unknown }).section;
    if (section === 'templates') return 'templates';
  }
  // 旧的 models 段已迁到引擎页；未知/缺省一律落提示词模板。
  return 'prompts';
}

export function CopyTab(): ReactElement {
  const location = useLocation();
  const navigate = useNavigate();
  const [section, setSection] = useState<CopySection>(() => sectionFromLocation(location.state));
  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <Alert
        type="info"
        showIcon
        title="生效优先级：出片预设槽位 > 提示词模板 > 代码默认"
        description="修改只影响新生成或重掷的方案；已生成方案是快照，不会自动改稿。"
      />
      <Tabs
        activeKey={section}
        onChange={(key) => { setSection(key as CopySection); }}
        tabBarExtraContent={(
          <Button type="link" size="small" onClick={() => { void navigate('/engines/llm'); }}>
            文案模型在「引擎」中配置
          </Button>
        )}
        items={[
          { key: 'prompts', label: '提示词模板', children: <PromptsTab /> },
          { key: 'templates', label: '出片预设', children: <TemplateManagerPanel showHint={false} /> },
        ]}
      />
    </div>
  );
}
