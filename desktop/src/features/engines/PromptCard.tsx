/** 提示词卡片：正文只给人话摘要，原文按需展开。
 *
 * 这页的常规任务是「哪条被我改过、要不要动它」，不是读 prompt。此前把 `current`
 * 全文铺在卡片正文里：一屏只装得下一张，而且看到的全是带 markdown 星号的机器文本，
 * 扫完也记不住哪条管什么。现在正文只留 description（何时跑 + 改坏会怎样，服务端
 * `llm_prompts.SPECS` 一处维护），原文收进「查看全文」，展开后限在可读宽度内。
 */
import { DownOutlined, EditOutlined, UndoOutlined, UpOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import { useState, type ReactElement } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { layout, tokens } from '../../styles/theme';

/** 展开后的可读区高度：超过就在卡内滚动，不把一屏写成三屏。 */
const BODY_MAX_HEIGHT = 420;

export function PromptCard({
  info,
  onEdit,
  onReset,
}: {
  info: PromptInfo;
  onEdit: (info: PromptInfo) => void;
  onReset: (info: PromptInfo) => void;
}): ReactElement {
  const [expanded, setExpanded] = useState(false);
  return (
    <PageSection
      title={info.title}
      extra={
        <span style={{ display: 'flex', gap: tokens.spaceSm }}>
          {info.overridden && (
            <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.colorWarning, alignSelf: 'center' }}>
              已修改
            </span>
          )}
          {info.overridden && (
            <Button
              size="small"
              icon={<UndoOutlined />}
              onClick={() => {
                onReset(info);
              }}
            >
              重置
            </Button>
          )}
          <EditButton onEdit={onEdit} info={info} />
        </span>
      }
    >
      <div
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
          maxWidth: layout.readable.width,
        }}
      >
        {info.description}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, marginTop: tokens.spaceSm }}>
        <Button
          size="small"
          type="text"
          icon={expanded ? <UpOutlined /> : <DownOutlined />}
          onClick={() => {
            setExpanded((value) => !value);
          }}
        >
          {expanded ? '收起全文' : '查看全文'}
        </Button>
        <span
          style={{
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            fontFamily: tokens.fontFamilyMono,
            color: tokens.textTertiary,
          }}
        >
          {info.current.length} 字
        </span>
      </div>
      {expanded && (
        <div
          style={{
            marginTop: tokens.spaceSm,
            padding: layout.card.padding,
            maxWidth: layout.readable.width,
            maxHeight: BODY_MAX_HEIGHT,
            overflow: 'auto',
            background: tokens.bgInput,
            borderRadius: tokens.radiusControl,
            fontFamily: tokens.fontFamilyMono,
            fontSize: tokens.text.badge.size,
            color: tokens.textSecondary,
            whiteSpace: 'pre-wrap',
            lineHeight: tokens.text.badge.leading,
          }}
        >
          {info.current}
        </div>
      )}
    </PageSection>
  );
}

function EditButton({
  onEdit,
  info,
}: {
  onEdit: (info: PromptInfo) => void;
  info: PromptInfo;
}): ReactElement {
  return (
    <Button
      size="small"
      icon={<EditOutlined />}
      onClick={() => {
        onEdit(info);
      }}
    >
      编辑
    </Button>
  );
}

/** tab 顶部使用说明。 */
export function PromptHint(): ReactElement {
  return (
    <div style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
      这些指令喂给出片链路里的每一次 LLM 调用。改坏了一条，点「重置」立即回代码默认；
      保存后下一次出片生效，不影响已生成的成片。
    </div>
  );
}
