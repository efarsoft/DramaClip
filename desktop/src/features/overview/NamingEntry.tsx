/** 概览「关键人物」就近的跨集命名入口。
 *
 * 跨集 AI/规则命名与故事档案重建是**项目级**能力，不再埋在单集详情的人物卡底部；
 * 概览看到一堆「未命名」时在这里一键打开抽屉处理。采纳建议后广播改名事件，
 * 概览自身（useOverview 监听）与保活的分析页映射会同源刷新。
 */
import { Button, Drawer } from 'antd';
import { useState } from 'react';
import type { ReactElement } from 'react';
import { CharacterSuggestionsBlock } from '../analysis/CharacterSuggestionsBlock';
import { StoryBibleBlock } from '../analysis/StoryBibleBlock';
import { StoryUnderstandingBlock } from '../analysis/StoryUnderstandingBlock';
import { emitSpeakerMappingChanged } from '../../services/speakerMappingEvents';
import { tokens } from '../../styles/theme';

const META = {
  fontSize: tokens.text.badge.size,
  lineHeight: tokens.text.badge.leading,
  color: tokens.textTertiary,
} as const;

export function NamingEntry({
  projectId,
  unnamedCount,
  onSuggestionsSettled,
}: {
  projectId: string;
  /** 全量人物中未命名数量；>0 时主按钮强提示，=0 时仍是手动扫描/档案入口。 */
  unnamedCount: number;
  /**
   * 命名建议整批处理完（采纳后无剩余待确认）时回调：概览据此自动重生成故事线，
   * 不必再手动点「重新生成」。仍有未决建议时不触发，避免中途反复调用模型。
   */
  onSuggestionsSettled?: () => void;
}): ReactElement {
  const [open, setOpen] = useState(false);
  const hasUnnamed = unnamedCount > 0;

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        flexWrap: 'wrap',
      }}
    >
      <Button
        size="small"
        type={hasUnnamed ? 'primary' : 'default'}
        onClick={() => {
          setOpen(true);
        }}
      >
        {hasUnnamed ? `跨集命名（${String(unnamedCount)} 位未命名）` : '全剧命名与档案'}
      </Button>
      <span style={META}>
        {hasUnnamed
          ? '跨集扫描称呼/自报，或用 AI 结合剧情消解；确认后写回人物映射并更新档案'
          : '可重新扫描命名建议或重建故事档案'}
      </span>

      <Drawer
        title="全剧命名与故事档案"
        open={open}
        onClose={() => {
          setOpen(false);
        }}
        size={600}
        destroyOnHidden
        footer={null}
      >
        <CharacterSuggestionsBlock
          projectId={projectId}
          onApplied={(result) => {
            emitSpeakerMappingChanged(projectId);
            if (result.pendingCount === 0) {
              onSuggestionsSettled?.();
            }
          }}
        />
        <div
          style={{
            marginTop: tokens.spaceLg,
            paddingTop: tokens.spaceMd,
            borderTop: `1px solid ${tokens.borderSecondary}`,
          }}
        >
          <div
            style={{
              fontSize: tokens.text.body.size,
              fontWeight: tokens.text.body.weightActive,
              marginBottom: tokens.spaceSm,
            }}
          >
            故事档案
          </div>
          <StoryBibleBlock projectId={projectId} />
        </div>
        <div
          style={{
            marginTop: tokens.spaceLg,
            paddingTop: tokens.spaceMd,
            borderTop: `1px solid ${tokens.borderSecondary}`,
          }}
        >
          <div
            style={{
              fontSize: tokens.text.body.size,
              fontWeight: tokens.text.body.weightActive,
              marginBottom: tokens.spaceSm,
            }}
          >
            故事理解与反推
          </div>
          <StoryUnderstandingBlock projectId={projectId} />
        </div>
      </Drawer>
    </div>
  );
}
