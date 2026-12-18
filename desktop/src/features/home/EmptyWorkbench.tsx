/** 无剧时的工作台空态（H3 §5.3）：图标 + 一句话 + 新建主按钮。
 *
 * 2026-12 改版：这里不再放整屏三步引导与配乐说明——首启引导降级为
 * SetupHints 可关闭轻提示（未装 ASR / 未配 LLM 时出现，关闭后本地记住），
 * 有剧后的同类事项归右栏 TodoList。本页唯一 primary 是「新增项目」，
 * 每屏 primary 至多 1 个（DSS §3.1）。
 */
import { Button } from 'antd';
import { FolderAddOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import type { ReactElement } from 'react';
import type { ModelInfo } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { SetupHints } from './SetupHints';

export interface EmptyWorkbenchProps {
  readonly creating: boolean;
  readonly onCreate: () => void;
  readonly models: readonly ModelInfo[] | null;
  readonly llmBaseUrl: string;
}

export function EmptyWorkbench({
  creating,
  onCreate,
  models,
  llmBaseUrl,
}: EmptyWorkbenchProps): ReactElement {
  const navigate = useNavigate();
  return (
    <section
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        minHeight: '100%',
        padding: tokens.space4xl,
        textAlign: 'center',
        background: tokens.bgContainer,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
      }}
    >
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: 72,
          height: 72,
          borderRadius: tokens.radiusCard,
          background: tokens.accentSoft,
          color: tokens.colorPrimary,
          fontSize: tokens.glyph.empty,
          marginBottom: tokens.spaceXl,
        }}
      >
        <FolderAddOutlined />
      </span>
      <h2
        style={{
          margin: 0,
          fontSize: tokens.text.sectionTitle.size,
          lineHeight: tokens.text.sectionTitle.leading,
          fontWeight: 600,
          color: tokens.textPrimary,
        }}
      >
        还没有剧
      </h2>
      <p
        style={{
          margin: `${tokens.spaceSm} 0 ${tokens.spaceXl}`,
          maxWidth: 440,
          fontSize: tokens.text.body.size,
          lineHeight: tokens.text.body.leading,
          color: tokens.textSecondary,
        }}
      >
        从一个素材文件夹开始，建立你的第一部剧。
      </p>

      <SetupHints
        models={models}
        llmBaseUrl={llmBaseUrl}
        onNavigate={(path) => {
          void navigate(path);
        }}
      />

      <Button type="primary" size="large" loading={creating} onClick={onCreate}>
        新增项目
      </Button>
    </section>
  );
}
